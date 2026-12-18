"""Canva operations: the agent-facing surface of Canva's hosted MCP server.

Sets: ``canva_designs`` (find, read, create, copy, resize, restructure and
import designs; jobs), ``canva_images`` (image generation, background
cut-out, layer separation, uploads), ``canva_export``, ``canva_editing``
(editing transactions), ``canva_folders``, ``canva_comments``,
``canva_brand`` (Brand Kits, brand templates, autofill) and ``canva_tools``
(account, Canva Help Center, every other Canva tool). The ``canva``
umbrella holds the everyday set.

Ids: designs start with "D" (a canva.com design link or canva.link
shortlink works too); uploaded images are media ids (``media_id``), and
videos and documents get ``video_id`` / ``file_id``.

Composite operations do in one step what Canva's tools split:
``create_canva_design`` and ``generate_canva_image`` wait for their jobs,
``upload_file_to_canva`` runs the single-use upload, ``export_canva_design``
saves the files before their links expire, and every design result carries
an ``edit_url`` to open it in Canva.

Intentionally NOT exposed as their own operations:
- Widget-only tools (design thumbnails for a UI, legacy candidate polling,
  widget telemetry): they serve Canva's in-chat widgets.
- Presenter notes and per-element reads: ``read_canva_design`` returns them
  (newer servers) or ``call_canva_tool`` reaches the dedicated tool.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op

_DESIGN_ID = {
    "type": "string",
    "required": True,
    "description": (
        "Design id (starts with D), a canva.com design link, or a canva.link shortlink."
    ),
    "example": "DAGk3mN8pQr",
}
_TXN = {
    "type": "string",
    "required": True,
    "description": "transaction_id from start_canva_edit.",
    "example": "",
}
_PAGE_INDEX = {
    "type": "integer",
    "required": True,
    "description": "Page to edit, counting from 1.",
    "example": 1,
}
_PAGES = {
    "type": "array",
    "items": {"type": "integer"},
    "required": False,
    "description": "Page numbers counting from 1. Omit for every page.",
    "example": [1, 2],
}
_LIMIT = {
    "type": "integer",
    "required": False,
    "description": "Results per page.",
    "example": 20,
}
_CONTINUATION = {
    "type": "string",
    "required": False,
    "description": "continuation token from the previous page of the same request.",
    "example": "",
}
_OWNERSHIP = {
    "type": "string",
    "required": False,
    "description": "any (default), owned or shared.",
    "example": "any",
}
_SAVE_DIR = {
    "type": "string",
    "required": False,
    "description": "Folder to save the files in. Canva's file links expire within minutes.",
    "example": "C:/Users/me/Pictures",
}
_MESSAGE = {
    "type": "string",
    "required": True,
    "description": "The text, visible to everyone with access to the design.",
    "example": "Can we try the logo in white here?",
}


def _wait(default: bool, what: str) -> Dict[str, Any]:
    return {
        "type": "boolean",
        "required": False,
        "description": f"Wait for {what} (usually under a minute). Otherwise returns the job_id at once for check_canva_job.",
        "example": default,
    }


_D = "canva_designs"
_U = "canva"


def _designs() -> List[Operation]:
    return [
        client_op(
            "search_canva_designs",
            "search_designs",
            description=(
                "Find the user's own and shared Canva designs by words in the "
                "title or content, or browse newest first. Each result has an "
                "edit_url."
            ),
            tags=(_D, _U),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Words to match. Omit to browse.",
                    "example": "pitch deck",
                },
                "ownership": _OWNERSHIP,
                "sort_by": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "Without a query: modified_descending (newest first), "
                        "modified_ascending, title_ascending or title_descending."
                    ),
                    "example": "modified_descending",
                },
                "design_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Only these types (Canva supports presentation).",
                    "example": ["presentation"],
                },
                "limit": _LIMIT,
                "continuation": _CONTINUATION,
            },
            display_param="query",
        ),
        client_op(
            "get_canva_design",
            "get_design",
            description=(
                "One design's title, owner, page count, dates, thumbnail and "
                "edit and view links."
            ),
            tags=(_D, _U),
            input_schema={"design_id": _DESIGN_ID},
            display_param="design_id",
        ),
        client_op(
            "read_canva_design",
            "read_design",
            description=(
                "The text and content of a design, page by page, with speaker "
                "notes where Canva returns them. Use to summarize a design or "
                "find what is on a page."
            ),
            tags=(_D, _U),
            input_schema={
                "design_id": _DESIGN_ID,
                "pages": _PAGES,
                "filter": {
                    "type": "object",
                    "required": False,
                    "description": (
                        "Canva's read filter (which data, pages or elements); "
                        "describe_canva_tool read-design shows its fields."
                    ),
                    "example": {},
                },
                "transaction_id": {
                    **_TXN,
                    "required": False,
                    "description": "Read the draft of an open edit instead of the saved design.",
                },
            },
            display_param="design_id",
        ),
        client_op(
            "list_canva_design_pages",
            "list_design_pages",
            description="A design's pages with their numbers and thumbnails (not for Canva Docs).",
            tags=(_D,),
            input_schema={
                "design_id": _DESIGN_ID,
                "offset": {
                    "type": "integer",
                    "required": False,
                    "description": "Page number to start from.",
                    "example": 1,
                },
                "limit": {**_LIMIT, "description": "Pages to return, 1-100."},
            },
            display_param="design_id",
        ),
        client_op(
            "resolve_canva_shortlink",
            "resolve_shortlink",
            description="The full design link behind a canva.link shortlink.",
            tags=(_D,),
            input_schema={
                "shortlink": {
                    "type": "string",
                    "required": True,
                    "description": "The canva.link URL or its id.",
                    "example": "https://canva.link/abc123",
                }
            },
            display_param="shortlink",
        ),
        client_op(
            "create_canva_design",
            "create_design",
            description=(
                "Create a new editable design from a brief: presentation, doc, "
                "poster, flyer, social post, resume, infographic and more. Waits "
                "for the design and returns its edit_url. Uses the user's Canva "
                "AI allowance. For a picture or illustration use "
                "generate_canva_image."
            ),
            parallelizable=False,
            tags=(_D, _U),
            input_schema={
                "brief": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Everything the user said: subject, purpose, audience, "
                        "exact wording, tone, colours, brand. Keep their detail."
                    ),
                    "example": "Instagram post announcing our summer sale, 30% off, bold and bright",
                },
                "format": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "Canva format name with orientation, e.g. Instagram Post, "
                        "Presentation, Flyer (Landscape A4). Usually omit."
                    ),
                    "example": "",
                },
                "design_type": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "Only for accounts on Canva's older generator: presentation, "
                        "doc, instagram_post, poster, flyer, logo, resume..."
                    ),
                    "example": "",
                },
                "outline": {
                    "type": "object",
                    "required": False,
                    "description": "Presentations: an outline with sections the user approved.",
                    "example": {},
                },
                "references": {
                    "type": "array",
                    "items": {},
                    "required": False,
                    "description": "Designs, templates, uploads or imported files to build from, by id, in order.",
                    "example": [],
                },
                "brand_kit_id": {
                    "type": "string",
                    "required": False,
                    "description": "From list_canva_brand_kits, when the user wants it on brand.",
                    "example": "",
                },
                "wait": _wait(True, "the design"),
            },
            display_param="brief",
        ),
        client_op(
            "create_canva_design_from_candidate",
            "create_design_from_candidate",
            description=(
                "Older generator only: turn the candidate the user chose from "
                "create_canva_design into an editable design."
            ),
            parallelizable=False,
            tags=(_D,),
            input_schema={
                "job_id": {
                    "type": "string",
                    "required": True,
                    "description": "job_id from create_canva_design.",
                    "example": "",
                },
                "candidate_id": {
                    "type": "string",
                    "required": True,
                    "description": "The candidate the user picked.",
                    "example": "",
                },
            },
            display_param="candidate_id",
        ),
        client_op(
            "check_canva_job",
            "check_job",
            description=(
                "Status and result of a design, image or layer-separation job "
                "started earlier. Can wait for it."
            ),
            tags=(_D, _U),
            input_schema={
                "job_id": {
                    "type": "string",
                    "required": True,
                    "description": "job_id from the call that started it.",
                    "example": "",
                },
                "continuation_token": {
                    "type": "string",
                    "required": False,
                    "description": "Latest token for the job, if this conversation did not start it.",
                    "example": "",
                },
                "kind": {
                    "type": "string",
                    "required": False,
                    "description": "design, image or layers, if this conversation did not start it.",
                    "example": "design",
                },
                "wait_seconds": {
                    "type": "integer",
                    "required": False,
                    "description": "Keep checking for up to this many seconds.",
                    "example": 60,
                },
            },
            display_param="job_id",
        ),
        client_op(
            "copy_canva_design",
            "copy_design",
            description="Duplicate a design, or chosen pages of it, into a new design.",
            parallelizable=False,
            tags=(_D,),
            input_schema={"design_id": _DESIGN_ID, "page_numbers": _PAGES},
            display_param="design_id",
        ),
        client_op(
            "resize_canva_design",
            "resize_design",
            description=(
                "A resized copy of a design with its layout rearranged to fit "
                "(the original stays). Needs Canva Pro or above."
            ),
            parallelizable=False,
            tags=(_D, _U),
            input_schema={
                "design_id": _DESIGN_ID,
                "preset": {
                    "type": "string",
                    "required": False,
                    "description": "presentation or whiteboard.",
                    "example": "",
                },
                "width": {
                    "type": "integer",
                    "required": False,
                    "description": "Custom width in pixels (with height).",
                    "example": 1080,
                },
                "height": {
                    "type": "integer",
                    "required": False,
                    "description": "Custom height in pixels (with width).",
                    "example": 1920,
                },
            },
            display_param="design_id",
        ),
        client_op(
            "merge_canva_designs",
            "merge_designs",
            description=(
                "Restructure designs by whole pages: build a new design from "
                "pages of others, or insert, move or delete pages in one design. "
                "One operation per call; deleted pages are gone for good, so "
                "confirm the exact change with the user first."
            ),
            destructive=True,
            parallelizable=False,
            tags=(_D,),
            input_schema={
                "type": {
                    "type": "string",
                    "required": True,
                    "description": "create_new_design or modify_existing_design.",
                    "example": "modify_existing_design",
                },
                "operations": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": True,
                    "description": (
                        "One operation: insert_pages, move_pages or delete_pages "
                        "(describe_canva_tool merge-designs gives their fields)."
                    ),
                    "example": [],
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Title of the new design (create_new_design).",
                    "example": "Q1 review",
                },
                "design_id": {
                    **_DESIGN_ID,
                    "required": False,
                    "description": "The design to change (modify_existing_design).",
                },
            },
            display_param="type",
        ),
        client_op(
            "import_canva_design_from_url",
            "import_design",
            description=(
                "Turn a file at a public https link into a new Canva design: "
                "PDF, PowerPoint, Keynote, Word, Excel, CSV, Photoshop, "
                "Illustrator or a web page."
            ),
            parallelizable=False,
            tags=(_D, _U),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "Public https link to the file.",
                    "example": "https://example.com/deck.pdf",
                },
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Name for the new design.",
                    "example": "Board deck",
                },
                "design_type": {
                    "type": "string",
                    "required": False,
                    "description": "Wanted format when clear: presentation, doc, sheet, a4, poster...",
                    "example": "presentation",
                },
            },
            display_param="name",
        ),
    ]


_I = "canva_images"


def _images() -> List[Operation]:
    return [
        client_op(
            "generate_canva_image",
            "generate_image",
            description=(
                "Generate an image, picture, illustration, icon or sticker from "
                "a prompt, or restyle reference images. Waits for the image. "
                "Uses the user's Canva AI allowance. For an editable layout "
                "(poster, post, slide) use create_canva_design."
            ),
            parallelizable=False,
            tags=(_I, _U),
            input_schema={
                "prompt": {
                    "type": "string",
                    "required": True,
                    "description": "The user's request, in their own words.",
                    "example": "A watercolor of a lighthouse at dawn",
                },
                "aspect_ratio": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "SQUARE_1_1, LANDSCAPE_16_9, LANDSCAPE_4_3, LANDSCAPE_3_2, "
                        "PORTRAIT_9_16, PORTRAIT_4_5, PORTRAIT_3_4, PORTRAIT_2_3 "
                        "(also 5_4, 2_1, 1_2). Omit unless asked."
                    ),
                    "example": "LANDSCAPE_16_9",
                },
                "reference_media_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "media_ids of images in Canva to edit or restyle.",
                    "example": [],
                },
                "reference_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Local image files to upload and use as references.",
                    "example": [],
                },
                "wait": _wait(True, "the image"),
                "save_dir": _SAVE_DIR,
            },
            display_param="prompt",
        ),
        client_op(
            "cut_out_canva_background",
            "cut_out_background",
            description=(
                "Remove an image's background, keeping the subject on a "
                "transparent backdrop. Returns a new image; the original stays."
            ),
            parallelizable=False,
            tags=(_I,),
            input_schema={
                "media_id": {
                    "type": "string",
                    "required": True,
                    "description": "media_id of an image in Canva (upload it first).",
                    "example": "",
                },
                "save_dir": _SAVE_DIR,
            },
            display_param="media_id",
        ),
        client_op(
            "separate_canva_image_layers",
            "separate_image_layers",
            description=(
                "Turn a flat PNG, JPEG or WebP graphic in Canva into a new design "
                "whose text, objects and background are separately editable. "
                "Works well for flat graphics, poorly for photos."
            ),
            parallelizable=False,
            tags=(_I,),
            input_schema={
                "asset_id": {
                    "type": "string",
                    "required": True,
                    "description": "The image's id in Canva (media_id from an upload).",
                    "example": "",
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Title for the new design.",
                    "example": "Summer sale poster",
                },
                "wait": _wait(True, "the design"),
            },
            display_param="asset_id",
        ),
        client_op(
            "upload_file_to_canva",
            "upload_file",
            description=(
                "Upload a local file (image, video, audio, PDF or document) to "
                "the user's Canva uploads. Returns its media_id, video_id or file_id."
            ),
            parallelizable=False,
            tags=(_I, _U),
            input_schema={
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "Path of the local file.",
                    "example": "C:/Users/me/Pictures/logo.png",
                }
            },
            display_param="file_path",
        ),
        client_op(
            "upload_canva_media_from_url",
            "upload_from_url",
            description=(
                "Add an image or video at a public https link to the user's "
                "Canva uploads. Returns its media_id."
            ),
            parallelizable=False,
            tags=(_I, _U),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "Public https link to the image or video.",
                    "example": "https://example.com/photo.jpg",
                },
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Name in Canva (defaults to the file name).",
                    "example": "Team photo",
                },
            },
            display_param="url",
        ),
        client_op(
            "get_canva_assets",
            "get_assets",
            description="Names, tags, types, dates and thumbnails of images and videos by id.",
            tags=(_I,),
            input_schema={
                "asset_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "Image or video ids (for example from a design's elements).",
                    "example": [],
                }
            },
            display_param=None,
        ),
    ]


_E = "canva_export"


def _export() -> List[Operation]:
    return [
        client_op(
            "get_canva_export_formats",
            "get_export_formats",
            description=(
                "The file types a design can export to (PDF, PNG, JPG, GIF, "
                "PowerPoint, video, CSV) and the pages available in each. Check "
                "before exporting."
            ),
            tags=(_E, _U),
            input_schema={"design_id": _DESIGN_ID},
            display_param="design_id",
        ),
        client_op(
            "export_canva_design",
            "export_design",
            description=(
                "Export a design to files and save them to save_dir (Canva's "
                "links expire within minutes). Premium elements need Canva Pro "
                "to export."
            ),
            tags=(_E, _U),
            input_schema={
                "design_id": _DESIGN_ID,
                "file_type": {
                    "type": "string",
                    "required": True,
                    "description": "pdf, png, jpg, gif, pptx or mp4.",
                    "example": "pdf",
                },
                "pages": _PAGES,
                "quality": {
                    "type": "string",
                    "required": False,
                    "description": "jpg: 1-100. mp4: e.g. horizontal_1080p, vertical_720p.",
                    "example": "",
                },
                "export_quality": {
                    "type": "string",
                    "required": False,
                    "description": "regular or pro (pro needs Canva Pro).",
                    "example": "regular",
                },
                "size": {
                    "type": "string",
                    "required": False,
                    "description": "pdf paper size: a4, a3, letter or legal.",
                    "example": "a4",
                },
                "width": {
                    "type": "integer",
                    "required": False,
                    "description": "Image width in pixels.",
                    "example": 1080,
                },
                "height": {
                    "type": "integer",
                    "required": False,
                    "description": "Image height in pixels.",
                    "example": 1080,
                },
                "lossless": {
                    "type": "boolean",
                    "required": False,
                    "description": "png without compression (Canva Pro).",
                    "example": False,
                },
                "transparent_background": {
                    "type": "boolean",
                    "required": False,
                    "description": "png with a transparent background (Canva Pro).",
                    "example": False,
                },
                "as_single_image": {
                    "type": "boolean",
                    "required": False,
                    "description": "png: all pages in one image.",
                    "example": False,
                },
                "save_dir": _SAVE_DIR,
            },
            display_param="design_id",
        ),
        client_op(
            "download_canva_file",
            "download_file",
            description=(
                "Save a Canva file link (export, generated image, thumbnail) to "
                "a folder before it expires."
            ),
            tags=(_E,),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "The https file link from a Canva result.",
                    "example": "",
                },
                "save_dir": {**_SAVE_DIR, "required": True},
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "File name to save as.",
                    "example": "poster.png",
                },
            },
            display_param="url",
        ),
    ]


_ED = "canva_editing"


def _editing() -> List[Operation]:
    return [
        client_op(
            "start_canva_edit",
            "start_edit",
            description=(
                "Open a design for editing. Returns a transaction_id and the "
                "design's editable text and image elements with their "
                "element_ids (the only valid ids for edits)."
            ),
            parallelizable=False,
            tags=(_ED, _U),
            input_schema={"design_id": _DESIGN_ID},
            display_param="design_id",
        ),
        client_op(
            "edit_canva_design",
            "edit_design",
            description=(
                "Apply edits inside an open edit: replace_text, "
                "find_and_replace_text, update_fill, insert_fill, delete_element, "
                "update_title and more. A draft until save_canva_edit."
            ),
            parallelizable=False,
            tags=(_ED, _U),
            input_schema={
                "transaction_id": _TXN,
                "page_index": _PAGE_INDEX,
                "operations": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": True,
                    "description": (
                        "Edits, e.g. {type: replace_text, element_id, text}; images "
                        "by asset_id (upload first, never a raw URL). "
                        "describe_canva_tool shows every operation's fields."
                    ),
                    "example": [
                        {
                            "type": "replace_text",
                            "element_id": "",
                            "text": "Summer Sale",
                        }
                    ],
                },
                "is_responsive": {
                    "type": "boolean",
                    "required": False,
                    "description": "The page is responsive (Canva Docs, websites); use find_and_replace_text there.",
                    "example": False,
                },
                "is_editable": {
                    "type": "boolean",
                    "required": False,
                    "description": "The page's isEditable value from the design's content.",
                    "example": True,
                },
                "is_empty": {
                    "type": "boolean",
                    "required": False,
                    "description": "A responsive page with no content yet.",
                    "example": False,
                },
            },
            display_param="transaction_id",
        ),
        client_op(
            "replace_canva_text",
            "replace_text",
            description="Replace the text of one element inside an open edit (a draft until saved).",
            parallelizable=False,
            tags=(_ED,),
            input_schema={
                "transaction_id": _TXN,
                "page_index": _PAGE_INDEX,
                "element_id": {
                    "type": "string",
                    "required": True,
                    "description": "Text element id from start_canva_edit.",
                    "example": "",
                },
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "The new text.",
                    "example": "Summer Sale",
                },
            },
            display_param="element_id",
        ),
        client_op(
            "preview_canva_edit",
            "preview_edit",
            description="A thumbnail of the draft, to show the user before saving.",
            tags=(_ED,),
            input_schema={
                "transaction_id": _TXN,
                "design_id": {
                    **_DESIGN_ID,
                    "required": False,
                    "description": "The design being edited (known when this conversation opened the edit).",
                },
                "page_index": {**_PAGE_INDEX, "required": False},
            },
            display_param="transaction_id",
        ),
        client_op(
            "save_canva_edit",
            "save_edit",
            description=(
                "Save every draft change of an open edit to the design. Only "
                "after the user approved the preview; cannot be undone."
            ),
            parallelizable=False,
            tags=(_ED, _U),
            input_schema={"transaction_id": _TXN},
            display_param="transaction_id",
        ),
        client_op(
            "discard_canva_edit",
            "discard_edit",
            description="Throw away every draft change of an open edit; the design stays as it was.",
            parallelizable=False,
            tags=(_ED,),
            input_schema={"transaction_id": _TXN},
            display_param="transaction_id",
        ),
    ]


_F = "canva_folders"
_FOLDER_ID = {
    "type": "string",
    "required": False,
    "description": "Folder id; root is the top level.",
    "example": "root",
}


def _folders() -> List[Operation]:
    return [
        client_op(
            "search_canva_folders",
            "search_folders",
            description="Find the user's own and shared Canva folders by name or tag.",
            tags=(_F,),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Words in the folder name or tags. Omit to browse.",
                    "example": "Marketing",
                },
                "ownership": _OWNERSHIP,
                "limit": _LIMIT,
                "continuation": _CONTINUATION,
            },
            display_param="query",
        ),
        client_op(
            "list_canva_folder_items",
            "list_folder_items",
            description="The designs, folders and images in a folder (root for the top level).",
            tags=(_F, _U),
            input_schema={
                "folder_id": _FOLDER_ID,
                "item_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Only these: design, folder, image.",
                    "example": ["design"],
                },
                "sort_by": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "modified_descending, modified_ascending, created_descending, "
                        "created_ascending, title_ascending or title_descending."
                    ),
                    "example": "modified_descending",
                },
                "continuation": _CONTINUATION,
            },
            display_param="folder_id",
        ),
        client_op(
            "create_canva_folder",
            "create_folder",
            description="Create a folder, at the top level or inside another folder.",
            parallelizable=False,
            tags=(_F,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Folder name.",
                    "example": "Launch assets",
                },
                "parent_folder_id": {
                    **_FOLDER_ID,
                    "description": "Where to create it; root is the top level.",
                },
            },
            display_param="name",
        ),
        client_op(
            "move_canva_item",
            "move_item",
            description="Move a design, folder or image into a folder (root for the top level).",
            parallelizable=False,
            tags=(_F,),
            input_schema={
                "item_id": {
                    "type": "string",
                    "required": True,
                    "description": "Design, folder or image id.",
                    "example": "",
                },
                "to_folder_id": {**_FOLDER_ID, "required": True},
            },
            display_param="item_id",
        ),
    ]


_C = "canva_comments"
_COMMENT_ID = {
    "type": "string",
    "required": True,
    "description": "Comment id from list_canva_comments.",
    "example": "",
}


def _comments() -> List[Operation]:
    return [
        client_op(
            "list_canva_comments",
            "list_comments",
            description="The comment threads on a design, with replies and mentions.",
            tags=(_C, _U),
            input_schema={
                "design_id": _DESIGN_ID,
                "limit": _LIMIT,
                "continuation": _CONTINUATION,
            },
            display_param="design_id",
        ),
        client_op(
            "list_canva_comment_replies",
            "list_replies",
            description="The replies in one comment thread.",
            tags=(_C,),
            input_schema={
                "design_id": _DESIGN_ID,
                "comment_id": _COMMENT_ID,
                "limit": _LIMIT,
                "continuation": _CONTINUATION,
            },
            display_param="comment_id",
        ),
        client_op(
            "comment_on_canva_design",
            "comment_on_design",
            description="Add a comment to a design.",
            parallelizable=False,
            tags=(_C, _U),
            input_schema={"design_id": _DESIGN_ID, "message": _MESSAGE},
            display_param="design_id",
        ),
        client_op(
            "reply_to_canva_comment",
            "reply_to_comment",
            description="Reply in a design's comment thread.",
            parallelizable=False,
            tags=(_C,),
            input_schema={
                "design_id": _DESIGN_ID,
                "comment_id": _COMMENT_ID,
                "message": _MESSAGE,
            },
            display_param="comment_id",
        ),
    ]


_B = "canva_brand"
_TEMPLATE_ID = {
    "type": "string",
    "required": True,
    "description": "Brand template id from search_canva_brand_templates.",
    "example": "",
}


def _brand() -> List[Operation]:
    return [
        client_op(
            "list_canva_brand_kits",
            "list_brand_kits",
            description="The user's Brand Kits (colours, fonts, logos). Canva Pro or above.",
            tags=(_B,),
            input_schema={"limit": _LIMIT, "continuation": _CONTINUATION},
            display_param=None,
        ),
        client_op(
            "search_canva_brand_templates",
            "search_brand_templates",
            description=(
                "Find the user's Brand Templates (reusable on-brand layouts), "
                "optionally only those with fillable fields. Canva Pro or above."
            ),
            tags=(_B,),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Words the user used to name it. Omit to browse.",
                    "example": "event flyer",
                },
                "dataset": {
                    "type": "string",
                    "required": False,
                    "description": "non_empty: only templates with fillable fields.",
                    "example": "non_empty",
                },
                "design_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Only these types (Canva supports presentation).",
                    "example": [],
                },
                "brand_kit_id": {
                    "type": "string",
                    "required": False,
                    "description": "Only templates of this Brand Kit.",
                    "example": "",
                },
                "limit": _LIMIT,
                "continuation": _CONTINUATION,
            },
            display_param="query",
        ),
        client_op(
            "get_canva_template_fields",
            "get_template_fields",
            description=(
                "The fillable data fields (name and type) of a Brand Template or "
                "an existing design. Empty means it cannot be autofilled."
            ),
            tags=(_B,),
            input_schema={
                "brand_template_id": {**_TEMPLATE_ID, "required": False},
                "design_id": {**_DESIGN_ID, "required": False},
            },
            display_param="brand_template_id",
        ),
        client_op(
            "create_canva_design_from_template",
            "create_design_from_template",
            description="Start a new design from a Brand Template, optionally with chosen pages.",
            parallelizable=False,
            tags=(_B,),
            input_schema={"brand_template_id": _TEMPLATE_ID, "page_numbers": _PAGES},
            display_param="brand_template_id",
        ),
        client_op(
            "autofill_canva_design",
            "autofill_design",
            description=(
                "Fill a Brand Template's or design's data fields with the user's "
                "text, images or chart data. Makes a new design unless "
                "update_in_place. Canva Pro or above."
            ),
            parallelizable=False,
            tags=(_B,),
            input_schema={
                "data": {
                    "type": "object",
                    "required": True,
                    "description": (
                        "Field name -> value matching the field's type, e.g. "
                        '{"title": {"type": "text", "text": "Spring Launch"}, '
                        '"photo": {"type": "image", "asset_id": "..."}}.'
                    ),
                    "example": {},
                },
                "brand_template_id": {**_TEMPLATE_ID, "required": False},
                "design_id": {**_DESIGN_ID, "required": False},
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Title of the new design.",
                    "example": "Spring Launch Flyer",
                },
                "update_in_place": {
                    "type": "boolean",
                    "required": False,
                    "description": "Overwrite the source design (cannot be undone). Only when the user asks.",
                    "example": False,
                },
            },
            display_param="brand_template_id",
        ),
        client_op(
            "create_canva_template_draft",
            "create_template_draft",
            description=(
                "An editable draft of a Brand Template (or its existing draft), to "
                "edit and then publish back."
            ),
            parallelizable=False,
            tags=(_B,),
            input_schema={"brand_template_id": _TEMPLATE_ID},
            display_param="brand_template_id",
        ),
        client_op(
            "publish_canva_brand_template",
            "publish_brand_template",
            description=(
                "Publish a design as a Brand Template for the user's whole team. "
                "Confirm with the user first."
            ),
            destructive=True,
            parallelizable=False,
            tags=(_B,),
            input_schema={"design_id": _DESIGN_ID},
            display_param="design_id",
        ),
    ]


_X = "canva_tools"


def _tools() -> List[Operation]:
    return [
        client_op(
            "get_canva_account",
            "get_account",
            description="Which Canva account and team this connection works in.",
            tags=(_X, _U),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "ask_canva_help",
            "ask_help",
            description=(
                "Canva's official Help Center answer to a how-to or "
                "troubleshooting question about Canva."
            ),
            tags=(_X, _U),
            input_schema={
                "question": {
                    "type": "string",
                    "required": True,
                    "description": "The question with its context (feature, error, device, plan).",
                    "example": "How do I add a QR code to a design?",
                }
            },
            display_param="question",
        ),
        client_op(
            "list_canva_tools",
            "list_tools",
            description="Every Canva tool this account offers, filtered by words.",
            tags=(_X,),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Words the tool name or description must contain.",
                    "example": "presenter",
                }
            },
            display_param="query",
        ),
        client_op(
            "describe_canva_tool",
            "describe_tool",
            description="One Canva tool's full description and input schema.",
            tags=(_X,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Tool name from list_canva_tools.",
                    "example": "merge-designs",
                }
            },
            display_param="name",
        ),
        client_op(
            "call_canva_tool",
            "call_any_tool",
            description=(
                "Run any Canva tool by name with its arguments (read its schema "
                "with describe_canva_tool first). Use for what no other Canva "
                "operation covers."
            ),
            destructive=True,
            parallelizable=False,
            tags=(_X, _U),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Tool name.",
                    "example": "get-presenter-notes",
                },
                "arguments": {
                    "type": "object",
                    "required": False,
                    "description": "Arguments by the tool's exact names.",
                    "example": {},
                },
            },
            display_param="name",
        ),
    ]


def build_operations() -> List[Operation]:
    return (
        _designs()
        + _images()
        + _export()
        + _editing()
        + _folders()
        + _comments()
        + _brand()
        + _tools()
    )
