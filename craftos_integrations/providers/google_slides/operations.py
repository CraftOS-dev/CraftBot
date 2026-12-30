"""Google Slides operations: schemas over GoogleSlidesClient.

No operation declares an ``account`` input: the host injects it to choose the
Google account.

Left out on purpose:

- Animations, transitions and the timing of a show: the API cannot touch them.
- Creating or editing layouts and masters: a template file does it better.
- Permanent deletion: a presentation goes to the trash.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op


def _p(kind: str, description: str, example: Any, required: bool = False) -> Dict:
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        item = example[0] if example else ""
        inner = {dict: "object", list: "array", int: "integer"}.get(
            type(item), "string"
        )
        schema["items"] = {"type": inner}
        if inner == "array":
            schema["items"]["items"] = {"type": "string"}
    return schema


_LINK = "https://docs.google.com/presentation/d/1EAYk18WDjIG-zp_0vLm3CsfQh_i8eXc67Jo2O9C6Vuc"
_DECK = {"presentation": _p("string", "Link, id or exact name.", _LINK, True)}
_SLIDE = {"slide": _p("integer", "Slide number, from 1.", 2, True)}
_SLIDES = _p("array", "Slide numbers.", [2, 3], True)
_SOME = _p("array", "Slide numbers (default: all).", [2, 3])
_ELEMENT = {
    "element": _p(
        "string",
        "Id from get_google_slide, or title, subtitle or body with the slide.",
        "title",
        True,
    ),
    "slide": _p("integer", "Slide number.", 2),
}
_COLOR = "#1a73e8, a simple name, or accent1 to accent6 of the theme."
_FOLDER = _p(
    "string",
    "Drive folder: link or id.",
    "https://drive.google.com/drive/folders/1dyUEebJaFnWa3Z4n0BFMVAXQ7mfUH11g",
)
_TEXT = _p(
    "string",
    "Text, or a list for bullets. **bold** and [links](https://...) work.",
    "Hi",
)
_PICTURE = "Web address, or a local PNG, JPG or GIF."
_PART = (
    "Each: {title, subtitle, body, left, right, image, table, chart, notes, "
    "background, layout, numbered}. body, left and right take a text or a list of "
    "bullets (a list inside a list goes one level in). image: web address or local "
    "file. table: rows of cells. chart: {spreadsheet, chart_id}. The layout follows "
    "from the content; layout names one: title, section, title_only, title_and_body, "
    "two_columns, main_point, big_number, caption, blank."
)
_SPEC = [
    {"title": "Acme in 2027", "subtitle": "Plan for the board"},
    {
        "title": "Three goals",
        "body": ["**Grow** in Asia", ["Two new offices"], "Ship faster"],
        "notes": "Pause here for questions.",
    },
]


def _box(left: Any = None, top: Any = None, width: Any = None, height: Any = None):
    """Four numbers for a place; with defaults they are optional."""
    out = {}
    for name, what, value, example in (
        ("left", "From the left", left, 10),
        ("top", "From the top", top, 20),
        ("width", "Width", width, 40),
        ("height", "Height", height, 30),
    ):
        note = "" if value is None else f" (default {value})"
        out[name] = _p(
            "number", f"{what}, percent of the slide{note}.", example, value is None
        )
    return out


FILES = "google_slides_files"
SLIDES = "google_slides_slides"
TEXT = "google_slides_text"
ELEMENTS = "google_slides_elements"
TABLES = "google_slides_tables"
COMMENTS = "google_slides_comments"
MAIN = "google_slides"


def _files() -> List[Operation]:
    return [
        client_op(
            "list_google_presentations",
            "list_presentations",
            description="Find presentations by name or content, latest first.",
            tags=(FILES, MAIN),
            input_schema={
                "search": _p("string", "Words in the name.", "board"),
                "containing": _p("string", "Words inside the file.", "Acme"),
                "mine": _p("boolean", "Only those the user owns.", False),
                "folder": _FOLDER,
                "limit": _p("integer", "Results (default 20, max 100).", 20),
                "page": _p("string", "next_page of the last answer.", ""),
            },
        ),
        client_op(
            "get_google_presentation",
            "get_presentation",
            description="Read a presentation: every slide's title, text and notes.",
            tags=(FILES, MAIN),
            input_schema={**_DECK},
        ),
        client_op(
            "create_google_presentation",
            "create_presentation",
            description=(
                "Create a presentation with all its slides, also in the look of an "
                "existing one."
            ),
            tags=(FILES, MAIN),
            parallelizable=False,
            input_schema={
                "title": _p("string", "Name of the file.", "Acme in 2027", True),
                "slides": _p("array", _PART, _SPEC),
                "template": _p(
                    "string", "Presentation whose look to use: link, id or name.", _LINK
                ),
                "folder": _FOLDER,
                "colors": _p(
                    "object",
                    "Theme colors: text, background, accent, accent2 to accent6, link.",
                    {"accent": "#0b8043"},
                ),
                "font": _p("string", "One font for all texts.", "Roboto"),
            },
        ),
        client_op(
            "fill_google_slides_template",
            "fill_template",
            description=(
                "Put values and pictures where a presentation says {{name}}, in a "
                "copy if wanted."
            ),
            tags=(FILES, TEXT, MAIN),
            parallelizable=False,
            local_paths=("images",),
            input_schema={
                **_DECK,
                "values": _p("object", "Texts by name.", {"client": "Acme"}),
                "images": _p(
                    "object",
                    f"Pictures by name. {_PICTURE}",
                    {"logo": "https://acme.com/logo.png"},
                ),
                "copy_as": _p(
                    "string", "Name of a copy to fill instead.", "Offer for Acme"
                ),
                "folder": _FOLDER,
            },
        ),
        client_op(
            "copy_google_presentation",
            "copy_presentation",
            description="Copy a presentation.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "name": _p("string", "Name of the copy.", "Board January"),
                "folder": _FOLDER,
            },
        ),
        client_op(
            "rename_google_presentation",
            "rename_presentation",
            description="Rename a presentation.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "name": _p("string", "New name.", "Board February", True),
            },
        ),
        client_op(
            "import_google_presentation",
            "import_file",
            description="Turn a local PowerPoint or ODP file into a presentation.",
            tags=(FILES,),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "Local file.", "C:/data/pitch.pptx", True),
                "name": _p("string", "Name (default: the file's).", "Pitch"),
                "folder": _FOLDER,
            },
        ),
        client_op(
            "export_google_presentation",
            "export_presentation",
            description="Save a presentation as a local .pptx, .pdf, .odp or .txt file.",
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                **_DECK,
                "file": _p("string", "New file.", "C:/data/pitch.pdf", True),
            },
        ),
        client_op(
            "share_google_presentation",
            "share_presentation",
            description="Share a presentation, or see who has access.",
            tags=(FILES, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                "who": _p(
                    "string", "Email address, or anyone. Omit to list.", "ben@acme.com"
                ),
                "role": _p(
                    "string", "viewer (default), commenter, editor or none.", "editor"
                ),
                "notify": _p("boolean", "Send them an email (default true).", True),
                "message": _p("string", "Text of that email.", "Here is the deck."),
            },
        ),
        client_op(
            "trash_google_presentation",
            "trash_presentation",
            description="Move a presentation to the trash.",
            tags=(FILES,),
            parallelizable=False,
            destructive=True,
            input_schema={**_DECK},
        ),
    ]


def _slides() -> List[Operation]:
    return [
        client_op(
            "add_google_slides",
            "add_slides",
            description="Add slides to a presentation in its own look.",
            tags=(SLIDES, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                "slides": _p("array", _PART, _SPEC, True),
                "position": _p("integer", "Number of the first (default: end).", 3),
            },
        ),
        client_op(
            "get_google_slide",
            "get_slide",
            description=(
                "See everything on one slide: elements with ids, places and texts."
            ),
            tags=(SLIDES, MAIN),
            input_schema={**_DECK, **_SLIDE},
        ),
        client_op(
            "save_google_slide_images",
            "save_slide_images",
            description=(
                "Save slides as PNG files, to look at the result or use them elsewhere."
            ),
            tags=(SLIDES, MAIN),
            local_paths=("folder",),
            input_schema={
                **_DECK,
                "folder": _p("string", "Local folder.", "C:/data/slides", True),
                "slides": _SOME,
                "size": _p("string", "small, medium or large (default).", "large"),
            },
        ),
        client_op(
            "duplicate_google_slide",
            "duplicate_slide",
            description="Copy a slide. The copy comes right after it.",
            tags=(SLIDES,),
            parallelizable=False,
            input_schema={**_DECK, **_SLIDE},
        ),
        client_op(
            "move_google_slides",
            "move_slides",
            description="Change the order of slides.",
            tags=(SLIDES, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                "slides": _SLIDES,
                "to": _p("integer", "New number of the first one.", 1, True),
            },
        ),
        client_op(
            "delete_google_slides",
            "delete_slides",
            description="Delete slides.",
            tags=(SLIDES, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={**_DECK, "slides": _SLIDES},
        ),
        client_op(
            "hide_google_slides",
            "hide_slides",
            description="Skip slides when presenting, or show them again.",
            tags=(SLIDES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "slides": _SLIDES,
                "hidden": _p("boolean", "false shows them again.", True),
            },
        ),
        client_op(
            "set_google_slides_notes",
            "set_notes",
            description="Write the speaker notes of slides.",
            tags=(SLIDES, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                "notes": _p(
                    "object", "Text by slide number.", {"2": "Tell the story."}, True
                ),
            },
        ),
        client_op(
            "set_google_slides_background",
            "set_background",
            description="Give slides a background color or picture.",
            tags=(SLIDES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "background": _p(
                    "string", f"{_COLOR} Or a picture. {_PICTURE}", "#0b1f3a", True
                ),
                "slides": _SOME,
            },
        ),
        client_op(
            "set_google_slides_look",
            "set_look",
            description="Change the theme colors or the font of the whole deck.",
            tags=(SLIDES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "colors": _p(
                    "object",
                    "By name: text, background, accent, accent2 to accent6, link.",
                    {"accent": "#0b8043", "text": "#202124"},
                ),
                "font": _p("string", "Font for all texts there are now.", "Roboto"),
            },
        ),
        client_op(
            "list_google_slides_layouts",
            "list_layouts",
            description="List the layouts a presentation offers for new slides.",
            tags=(SLIDES,),
            input_schema={**_DECK},
        ),
    ]


def _text() -> List[Operation]:
    return [
        client_op(
            "set_google_slide_text",
            "set_text",
            description="Replace the text of a title, body, box or shape.",
            tags=(TEXT, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_ELEMENT,
                "text": {**_TEXT, "required": True},
                "numbered": _p("boolean", "Numbers instead of bullets.", False),
            },
        ),
        client_op(
            "add_google_slide_text",
            "add_text",
            description="Add a text box.",
            tags=(TEXT, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "text": {**_TEXT, "required": True},
                **_box(),
                "font_size": _p("number", "Size in points.", 18),
                "bold": _p("boolean", "Bold.", True),
                "color": _p("string", _COLOR, "accent1"),
                "font": _p("string", "Font.", "Roboto"),
                "align": _p("string", "left, center, right or justify.", "center"),
            },
        ),
        client_op(
            "format_google_slide_text",
            "format_text",
            description="Style the text of an element, or only some words in it.",
            tags=(TEXT, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_ELEMENT,
                "only": _p("string", "Only these words.", "2027"),
                "bold": _p("boolean", "Bold.", True),
                "italic": _p("boolean", "Italic.", False),
                "underline": _p("boolean", "Underlined.", False),
                "strikethrough": _p("boolean", "Struck through.", False),
                "font": _p("string", "Font.", "Roboto"),
                "font_size": _p("number", "Size in points.", 28),
                "color": _p("string", _COLOR, "accent1"),
                "highlight": _p("string", "Color behind the text.", "yellow"),
                "link": _p("string", "Web address.", "https://acme.com"),
                "align": _p("string", "left, center, right or justify.", "left"),
                "line_spacing": _p("number", "100 is single.", 115),
            },
        ),
        client_op(
            "replace_google_slides_text",
            "replace_text",
            description="Replace a text everywhere, or on some slides.",
            tags=(TEXT, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                "find": _p("string", "Text to replace.", "2026", True),
                "replacement": _p("string", "New text.", "2027", True),
                "slides": _SOME,
                "match_case": _p("boolean", "Capitals matter.", False),
            },
        ),
    ]


def _elements() -> List[Operation]:
    layer = _p("string", "front, forward, backward or back.", "back")
    return [
        client_op(
            "add_google_slide_image",
            "add_image",
            description="Add a picture. It keeps its proportions inside the box.",
            tags=(ELEMENTS, MAIN),
            parallelizable=False,
            local_paths=("image",),
            input_schema={
                **_DECK,
                **_SLIDE,
                "image": _p("string", _PICTURE, "https://acme.com/office.jpg", True),
                **_box(10, 20, 80, 70),
                "alt_text": _p(
                    "string", "What it shows, for blind readers.", "Our office"
                ),
            },
        ),
        client_op(
            "replace_google_slide_image",
            "replace_image",
            description="Swap a picture and keep its place.",
            tags=(ELEMENTS,),
            parallelizable=False,
            local_paths=("image",),
            input_schema={
                **_DECK,
                **_ELEMENT,
                "image": _p("string", _PICTURE, "https://acme.com/new.jpg", True),
                "crop": _p("boolean", "Fill the place and cut the rest.", False),
            },
        ),
        client_op(
            "add_google_slide_shape",
            "add_shape",
            description="Add a shape, with text if wanted.",
            tags=(ELEMENTS, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "shape": _p(
                    "string",
                    "rectangle, rounded_rectangle, circle, triangle, diamond, hexagon, "
                    "star, arrow, left_arrow, up_arrow, down_arrow, chevron, callout, "
                    "cloud or heart.",
                    "rounded_rectangle",
                    True,
                ),
                **_box(),
                "text": _p("string", "Text inside.", "Step 1"),
                "fill": _p("string", f"{_COLOR} Or none.", "accent1"),
                "outline": _p("string", "Line color, or none.", "none"),
                "color": _p("string", "Text color.", "white"),
                "font_size": _p("number", "Size in points.", 16),
            },
        ),
        client_op(
            "add_google_slide_line",
            "add_line",
            description="Draw a line or an arrow between two points.",
            tags=(ELEMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "from_left": _p("number", "Start, percent from the left.", 10, True),
                "from_top": _p("number", "Start, percent from the top.", 50, True),
                "to_left": _p("number", "End, percent from the left.", 60, True),
                "to_top": _p("number", "End, percent from the top.", 50, True),
                "color": _p("string", _COLOR, "gray"),
                "thickness": _p("number", "Points.", 2),
                "dash": _p("string", "solid, dashed or dotted.", "dashed"),
                "arrow": _p("boolean", "Arrow at the end.", True),
            },
        ),
        client_op(
            "add_google_slide_video",
            "add_video",
            description="Add a YouTube video or a video from Drive.",
            tags=(ELEMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "video": _p(
                    "string",
                    "Link.",
                    "https://www.youtube.com/watch?v=7U3axjORYZ0",
                    True,
                ),
                **_box(15, 20, 70, 70),
                "autoplay": _p("boolean", "Start by itself.", False),
            },
        ),
        client_op(
            "add_google_slide_chart",
            "add_chart",
            description="Add a chart from a Google spreadsheet.",
            tags=(ELEMENTS, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "spreadsheet": _p(
                    "string",
                    "Link or id.",
                    "https://docs.google.com/spreadsheets/d/"
                    "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
                    True,
                ),
                "chart_id": _p(
                    "integer", "Id from get_google_spreadsheet.", 1857464, True
                ),
                **_box(10, 20, 80, 70),
                "linked": _p("boolean", "Can be refreshed (default true).", True),
            },
        ),
        client_op(
            "refresh_google_slides_charts",
            "refresh_charts",
            description="Bring all charts from spreadsheets up to date.",
            tags=(ELEMENTS,),
            parallelizable=False,
            input_schema={**_DECK},
        ),
        client_op(
            "move_google_slide_element",
            "move_element",
            description="Move or resize an element.",
            tags=(ELEMENTS, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_ELEMENT,
                **{k: {**v, "required": False} for k, v in _box().items()},
            },
        ),
        client_op(
            "style_google_slide_element",
            "style_element",
            description="Change fill, outline, layer or description of an element.",
            tags=(ELEMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_ELEMENT,
                "fill": _p("string", f"{_COLOR} Or none.", "accent2"),
                "opacity": _p("number", "Of the fill, 0 to 100.", 80),
                "outline": _p("string", "Line color, or none.", "gray"),
                "outline_width": _p("number", "Points.", 1),
                "vertical_align": _p("string", "top, middle or bottom.", "middle"),
                "alt_text": _p("string", "What it shows.", "Sales per month"),
                "layer": layer,
            },
        ),
        client_op(
            "group_google_slide_elements",
            "group_elements",
            description="Group elements of a slide, or take a group apart.",
            tags=(ELEMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                "elements": _p("array", "Element ids.", ["e_1a2b3c", "e_4d5e6f"], True),
                "ungroup": _p("boolean", "Take groups apart.", False),
            },
        ),
        client_op(
            "delete_google_slide_elements",
            "delete_elements",
            description="Delete elements from a slide.",
            tags=(ELEMENTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                **_DECK,
                "elements": _p("array", "Element ids.", ["e_1a2b3c"], True),
            },
        ),
    ]


def _tables() -> List[Operation]:
    table = {
        "element": _p(
            "string", "Id of the table, or table with the slide.", "table", True
        ),
        "slide": _p("integer", "Slide number.", 2),
    }
    numbers = _p("array", "Numbers, from 1.", [3])
    return [
        client_op(
            "add_google_slide_table",
            "add_table",
            description="Add a table. The first row is the heading.",
            tags=(TABLES, MAIN),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "rows": _p(
                    "array", "Rows of cells.", [["Year", "Sales"], ["2026", 12]], True
                ),
                **_box(4, 22, 92, 60),
            },
        ),
        client_op(
            "update_google_slide_table",
            "update_table",
            description="Write cells of a table.",
            tags=(TABLES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **table,
                "cells": _p(
                    "array",
                    "Each: {row, column, text}, counted from 1.",
                    [{"row": 2, "column": 1, "text": "2027"}],
                    True,
                ),
            },
        ),
        client_op(
            "resize_google_slide_table",
            "change_table_size",
            description="Add or delete rows and columns of a table.",
            tags=(TABLES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                **_DECK,
                **table,
                "add_rows": _p("integer", "How many.", 1),
                "add_columns": _p("integer", "How many.", 1),
                "after": _p("integer", "After this one (default: the last).", 2),
                "delete_rows": numbers,
                "delete_columns": numbers,
            },
        ),
        client_op(
            "format_google_slide_table",
            "format_table",
            description="Style rows, columns or all of a table.",
            tags=(TABLES,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **table,
                "rows": _p("array", "Only these rows.", [1]),
                "columns": _p("array", "Only these columns.", [2]),
                "fill": _p("string", _COLOR, "accent1"),
                "color": _p("string", "Text color.", "white"),
                "bold": _p("boolean", "Bold.", True),
                "font_size": _p("number", "Size in points.", 14),
                "align": _p("string", "left, center or right.", "right"),
                "vertical_align": _p("string", "top, middle or bottom.", "middle"),
            },
        ),
    ]


def _comments() -> List[Operation]:
    comment = {"comment_id": _p("string", "Comment id.", "AAAABK1a2b3", True)}
    return [
        client_op(
            "list_google_slides_comments",
            "list_comments",
            description="Read the comments with their slides and answers.",
            tags=(COMMENTS,),
            input_schema={
                **_DECK,
                "include_resolved": _p("boolean", "Also closed ones.", False),
            },
        ),
        client_op(
            "add_google_slides_comment",
            "add_comment",
            description="Comment on a slide or an element, or assign a task there.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **_SLIDE,
                "text": _p("string", "Comment.", "Is this number right?", True),
                "element": {**_ELEMENT["element"], "required": False},
                "assign_to": _p("string", "Email of who should act.", "ben@acme.com"),
            },
        ),
        client_op(
            "reply_google_slides_comment",
            "reply_comment",
            description="Answer a comment, and close or reopen it.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                **_DECK,
                **comment,
                "text": _p("string", "Answer.", "Fixed."),
                "resolve": _p("boolean", "true closes, false reopens.", True),
            },
        ),
        client_op(
            "delete_google_slides_comment",
            "delete_comment",
            description="Delete a comment the user wrote.",
            tags=(COMMENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={**_DECK, **comment},
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_files(),
        *_slides(),
        *_text(),
        *_elements(),
        *_tables(),
        *_comments(),
    ]
