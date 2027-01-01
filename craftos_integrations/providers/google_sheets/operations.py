"""Google Sheets operations: schemas over GoogleSheetsClient.

No operation declares an ``account`` input: the host injects it to choose the
Google account. "Spreadsheet" is the file, "sheet" is one tab in it.

Left out on purpose:

- BigQuery and Looker sheets, developer metadata, slicers, row groups and the
  rarer chart kinds: set up by hand once, or invisible to the user.
- Permanent deletion: a spreadsheet goes to the trash.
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
        inner = {dict: "object", list: "array"}.get(type(item), "string")
        schema["items"] = {"type": inner}
        if inner == "array":
            schema["items"]["items"] = {"type": "string"}
    return schema


_LINK = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
_BOOK = {"spreadsheet": _p("string", "Link, id or exact name.", _LINK, True)}
_SHEET = {"sheet": _p("string", "Sheet name (default: the first).", "Leads")}
_RANGE = {
    "range": _p("string", "Leads!A1:C10, A:C, or a sheet name.", "Leads!A1:D50", True)
}
_RANGES = {"ranges": _p("array", "Ranges.", ["Leads!A1:D1"], True)}
_LINES = {
    "range": _p("string", "Whole rows (5:8) or columns (B:C).", "Leads!5:8", True)
}
_HEADER_ROW = {"header_row": _p("integer", "Row with the headings (default 1).", 1)}
_WHERE = _p(
    "object",
    "Conditions by column, all must hold: a value, or {op: value}. Ops: equals, "
    "not_equals, contains, not_contains, starts_with, in, empty, >, >=, <, <=.",
    {"Status": "Open", "Amount": {">": 100}},
)
_OP = _p(
    "string",
    "equals, not_equals, >, >=, <, <=, between, contains, not_contains, "
    "starts_with, ends_with, date_is, before, after, empty, not_empty, formula.",
    ">",
)
_VALUE = _p("string", "Value to compare with; a list of two for between.", "100")
_COLOR = "#1a73e8 or a simple name such as light green."

FILES = "google_sheets_files"
VALUES = "google_sheets_values"
RECORDS = "google_sheets_records"
TABS = "google_sheets_tabs"
LAYOUT = "google_sheets_layout"
FORMAT = "google_sheets_format"
DATA = "google_sheets_data"
CHARTS = "google_sheets_charts"
COMMENTS = "google_sheets_comments"
MAIN = "google_sheets"


def _files() -> List[Operation]:
    folder = _p(
        "string",
        "Drive folder: link or id.",
        "https://drive.google.com/drive/folders/1dyUEebJaFnWa3Z4n0BFMVAXQ7mfUH11g",
    )
    return [
        client_op(
            "list_google_spreadsheets",
            "list_spreadsheets",
            description="Find spreadsheets by name or content, latest first.",
            tags=(FILES, MAIN),
            input_schema={
                "search": _p("string", "Words in the name.", "budget"),
                "containing": _p("string", "Words inside the file.", "Acme"),
                "mine": _p("boolean", "Only those the user owns.", False),
                "folder": folder,
                "limit": _p("integer", "Results (default 20, max 100).", 20),
                "page": _p("string", "next_page of the last answer.", ""),
            },
        ),
        client_op(
            "get_google_spreadsheet",
            "get_spreadsheet",
            description=(
                "See what is in a spreadsheet: its sheets, their first rows, tables, "
                "charts, filters and named ranges. Start here."
            ),
            tags=(FILES, MAIN),
            input_schema={
                **_BOOK,
                "first_rows": _p("integer", "Rows shown of each (default 3).", 3),
            },
        ),
        client_op(
            "create_google_spreadsheet",
            "create_spreadsheet",
            description="Create a spreadsheet, with sheets and rows if given.",
            tags=(FILES, MAIN),
            parallelizable=False,
            input_schema={
                "title": _p("string", "Name.", "Sales 2027", True),
                "sheets": _p(
                    "array",
                    "Each: {name, header, rows}.",
                    [
                        {
                            "name": "Leads",
                            "header": ["Name", "Amount"],
                            "rows": [["A", 5]],
                        }
                    ],
                ),
                "folder": folder,
            },
        ),
        client_op(
            "update_google_spreadsheet",
            "update_spreadsheet",
            description="Change a spreadsheet's name, locale or time zone.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "title": _p("string", "New name.", "Sales 2028"),
                "locale": _p("string", "Locale for dates and numbers.", "en_GB"),
                "time_zone": _p("string", "Time zone.", "Asia/Tokyo"),
            },
        ),
        client_op(
            "copy_google_spreadsheet",
            "copy_spreadsheet",
            description="Copy a spreadsheet, for example a template.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "name": _p("string", "Name of the copy.", "Budget January"),
                "folder": folder,
            },
        ),
        client_op(
            "import_google_spreadsheet",
            "import_file",
            description="Turn a local Excel, CSV or ODS file into a spreadsheet.",
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "Local file.", "C:/data/leads.xlsx", True),
                "name": _p("string", "Name (default: the file's).", "Leads"),
                "folder": folder,
            },
        ),
        client_op(
            "export_google_spreadsheet",
            "export_spreadsheet",
            description=(
                "Save a spreadsheet as a local .xlsx, .ods or .pdf file, or one sheet "
                "as .csv or .tsv."
            ),
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                **_BOOK,
                "file": _p("string", "New file.", "C:/data/sales.xlsx", True),
                "sheet": _p("string", "The sheet, for .csv and .tsv.", "Leads"),
            },
        ),
        client_op(
            "share_google_spreadsheet",
            "share_spreadsheet",
            description="Share a spreadsheet, or see who has access.",
            tags=(FILES, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "who": _p(
                    "string", "Email address, or anyone. Omit to list.", "ben@acme.com"
                ),
                "role": _p(
                    "string", "viewer (default), commenter, editor or none.", "editor"
                ),
                "notify": _p("boolean", "Send them an email (default true).", True),
                "message": _p("string", "Text of that email.", "Here are the numbers."),
            },
        ),
        client_op(
            "trash_google_spreadsheet",
            "trash_spreadsheet",
            description="Move a spreadsheet to the trash.",
            tags=(FILES,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK},
        ),
    ]


def _values() -> List[Operation]:
    typed = _p(
        "boolean",
        "As if typed: dates, numbers and =formulas work (default true).",
        True,
    )
    return [
        client_op(
            "read_google_sheet_values",
            "read_values",
            description="Read cells.",
            tags=(VALUES, MAIN),
            input_schema={
                **_BOOK,
                "ranges": _p("array", "Ranges or sheet names.", ["Leads!A1:D50"], True),
                "show": _p("string", "shown (default), raw or formulas.", "formulas"),
                "max_rows": _p("integer", "Rows per range (default 500).", 500),
            },
        ),
        client_op(
            "write_google_sheet_values",
            "write_values",
            description=(
                "Write cells, numbers and formulas, from a cell on. Overwrites what is "
                "there."
            ),
            tags=(VALUES, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "range": _p("string", "First cell or range.", "Leads!A2", True),
                "rows": _p(
                    "array", "Rows of cells.", [["Ava", 120], ["Ben", "=B2*2"]], True
                ),
                "as_typed": typed,
                "more": _p(
                    "array",
                    "Other places at the same time: {range, rows}.",
                    [{"range": "Leads!F1", "rows": [["Total"]]}],
                ),
            },
        ),
        client_op(
            "clear_google_sheet_values",
            "clear_values",
            description="Empty cells. Their format stays.",
            tags=(VALUES,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, **_RANGES},
        ),
        client_op(
            "find_in_google_spreadsheet",
            "find_cells",
            description="Find the cells that contain a text, in all sheets.",
            tags=(VALUES, MAIN),
            input_schema={
                **_BOOK,
                "text": _p("string", "What to find.", "Acme", True),
                "sheet": _p("string", "Only this sheet.", "Leads"),
                "whole_cell": _p("boolean", "The whole cell must match.", False),
                "regex": _p("boolean", "The text is a pattern.", False),
                "in_formulas": _p("boolean", "Search the formulas.", False),
                "limit": _p("integer", "Cells (default 50).", 50),
            },
        ),
        client_op(
            "replace_in_google_spreadsheet",
            "replace_text",
            description="Replace a text everywhere, or in one range.",
            tags=(VALUES,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "find": _p("string", "Text to replace.", "Acme Inc", True),
                "replacement": _p("string", "New text.", "Acme Ltd", True),
                "range": _p("string", "Only here.", "Leads"),
                "whole_cell": _p("boolean", "The whole cell must match.", False),
                "match_case": _p("boolean", "Capitals matter.", False),
                "regex": _p("boolean", "The text is a pattern.", False),
                "in_formulas": _p("boolean", "Also inside formulas.", False),
            },
        ),
        client_op(
            "import_csv_to_google_sheet",
            "import_csv",
            description="Load a local CSV file into a sheet.",
            tags=(VALUES,),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                **_BOOK,
                "file": _p("string", "Local file.", "C:/data/leads.csv", True),
                "sheet": _p("string", "Sheet (default: named like the file).", "Leads"),
                "mode": _p("string", "new (default), replace or append.", "append"),
                "delimiter": _p("string", "Separator, if not found by itself.", ";"),
            },
        ),
    ]


def _records() -> List[Operation]:
    return [
        client_op(
            "read_google_sheet_records",
            "read_records",
            description=(
                "Read rows by their headings, with conditions and order. Gives each "
                "row's number."
            ),
            tags=(RECORDS, MAIN),
            input_schema={
                **_BOOK,
                **_SHEET,
                "where": _WHERE,
                "columns": _p("array", "Only these.", ["Name", "Amount"]),
                "sort_by": _p(
                    "string", "Column; a minus sorts high to low.", "-Amount"
                ),
                "limit": _p("integer", "Rows (default 100, max 2000).", 100),
                "offset": _p("integer", "Rows to skip.", 0),
                **_HEADER_ROW,
            },
        ),
        client_op(
            "summarize_google_sheet_records",
            "summarize_records",
            description=(
                "Work out sums, counts and averages of rows, by group. Exact: use it "
                "instead of adding up yourself."
            ),
            tags=(RECORDS, MAIN),
            input_schema={
                **_BOOK,
                "values": _p(
                    "array",
                    "Each: {column, function}. Functions: sum, count, count_numbers, "
                    "count_unique, average, min, max, median.",
                    [{"column": "Amount", "function": "sum"}],
                    True,
                ),
                "group_by": _p("array", "Columns.", ["Status"]),
                "where": _WHERE,
                **_SHEET,
                **_HEADER_ROW,
                "limit": _p("integer", "Groups (default 100).", 100),
            },
        ),
        client_op(
            "append_google_sheet_rows",
            "append_records",
            description=(
                "Add rows below the last one, by heading or as lists of cells. An "
                "empty sheet gets the headings first."
            ),
            tags=(RECORDS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "rows": _p(
                    "array",
                    "Objects by heading, or lists of cells.",
                    [{"Name": "Ava", "Amount": 120}],
                    True,
                ),
                **_SHEET,
                "as_typed": _p(
                    "boolean",
                    "As if typed: dates, numbers and =formulas work (default true).",
                    True,
                ),
                **_HEADER_ROW,
            },
        ),
        client_op(
            "update_google_sheet_records",
            "update_records",
            description="Set columns in every row that matches.",
            tags=(RECORDS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "where": {**_WHERE, "required": True},
                "set": _p("object", "New values.", {"Status": "Won"}, True),
                **_SHEET,
                **_HEADER_ROW,
            },
        ),
        client_op(
            "upsert_google_sheet_records",
            "upsert_records",
            description=(
                "Update the rows with a matching key and add the ones that are new."
            ),
            tags=(RECORDS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "key": _p("string", "Column that identifies a row.", "Email", True),
                "records": _p(
                    "array",
                    "Objects by heading.",
                    [{"Email": "ava@acme.com", "Status": "Won"}],
                    True,
                ),
                **_SHEET,
                **_HEADER_ROW,
            },
        ),
        client_op(
            "delete_google_sheet_records",
            "delete_records",
            description="Delete every row that matches.",
            tags=(RECORDS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                **_BOOK,
                "where": {**_WHERE, "required": True},
                **_SHEET,
                **_HEADER_ROW,
            },
        ),
    ]


def _tabs() -> List[Operation]:
    sheet = {"sheet": _p("string", "Sheet name.", "Leads", True)}
    return [
        client_op(
            "add_google_sheet",
            "add_sheet",
            description="Add a sheet to a spreadsheet.",
            tags=(TABS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "name": _p("string", "Name.", "February", True),
                "header": _p("array", "Headings.", ["Name", "Amount"]),
                "rows": _p("integer", "Rows (default 1000).", 1000),
                "columns": _p("integer", "Columns (default 26).", 26),
                "position": _p("integer", "Place, from 1 (default: last).", 1),
            },
        ),
        client_op(
            "update_google_sheet",
            "update_sheet",
            description="Rename, move, color, hide, resize a sheet, or freeze rows.",
            tags=(TABS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **sheet,
                "name": _p("string", "New name.", "Leads 2027"),
                "color": _p("string", f"Tab color: {_COLOR}", "green"),
                "hidden": _p("boolean", "Hide or show.", False),
                "position": _p("integer", "Place, from 1.", 1),
                "frozen_rows": _p("integer", "Rows that stay on top.", 1),
                "frozen_columns": _p("integer", "Columns that stay left.", 1),
                "rows": _p("integer", "Number of rows. Fewer cuts rows off.", 2000),
                "columns": _p("integer", "Number of columns.", 30),
                "gridlines": _p("boolean", "Show the grid lines.", False),
            },
        ),
        client_op(
            "copy_google_sheet",
            "duplicate_sheet",
            description="Copy a sheet, in the same or into another spreadsheet.",
            tags=(TABS,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **sheet,
                "name": _p("string", "Name of the copy.", "March"),
                "to_spreadsheet": _p("string", "The other spreadsheet.", _LINK),
            },
        ),
        client_op(
            "delete_google_sheet",
            "delete_sheet",
            description="Delete a sheet with everything in it.",
            tags=(TABS,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, **sheet},
        ),
    ]


def _layout() -> List[Operation]:
    return [
        client_op(
            "insert_google_sheet_rows",
            "insert_lines",
            description=(
                "Insert empty rows or columns. The ones named move down or right: 5:8 "
                "puts four rows above the old row 5."
            ),
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={**_BOOK, **_LINES},
        ),
        client_op(
            "delete_google_sheet_rows",
            "delete_lines",
            description="Delete rows or columns by their place.",
            tags=(LAYOUT,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, **_LINES},
        ),
        client_op(
            "move_google_sheet_rows",
            "move_lines",
            description="Move rows or columns.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_LINES,
                "before": _p("string", "Row number or column letter.", "2", True),
            },
        ),
        client_op(
            "resize_google_sheet_rows",
            "size_lines",
            description="Set the width of columns or height of rows, fit or hide them.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_LINES,
                "pixels": _p("integer", "Size.", 160),
                "fit": _p("boolean", "Fit to the content.", True),
                "hidden": _p("boolean", "Hide or show.", False),
            },
        ),
        client_op(
            "sort_google_sheet_range",
            "sort_rows",
            description="Sort rows in the sheet itself.",
            tags=(LAYOUT, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "by": _p(
                    "array",
                    "Headings or letters; a minus sorts high to low.",
                    ["Status", "-Amount"],
                    True,
                ),
                "has_header": _p("boolean", "First row stays (default true).", True),
            },
        ),
        client_op(
            "copy_google_sheet_range",
            "copy_cells",
            description="Copy or move cells with their format.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "source": _p("string", "From.", "Leads!A1:D10", True),
                "to": _p("string", "First cell or range.", "Archive!A1", True),
                "what": _p(
                    "string",
                    "all (default), values, formats, formulas, validation or "
                    "conditional_formats.",
                    "values",
                ),
                "move": _p("boolean", "Move instead.", False),
                "transpose": _p("boolean", "Swap rows and columns.", False),
            },
        ),
        client_op(
            "fill_google_sheet_range",
            "fill_cells",
            description="Continue a formula or a series over more rows or columns.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "source": _p("string", "Cells to continue.", "Leads!E2", True),
                "rows": _p("integer", "Rows down; negative goes up.", 50),
                "columns": _p("integer", "Columns right; negative goes left.", 0),
            },
        ),
        client_op(
            "merge_google_sheet_cells",
            "merge_cells",
            description="Merge cells, or split merged ones.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "how": _p("string", "all (default), rows, columns or none.", "all"),
            },
        ),
        client_op(
            "remove_google_sheet_duplicates",
            "remove_duplicates",
            description="Delete rows that repeat an earlier row.",
            tags=(LAYOUT,),
            parallelizable=False,
            destructive=True,
            input_schema={
                **_BOOK,
                **_RANGE,
                "columns": _p("array", "Compare only these columns.", ["Email"]),
            },
        ),
        client_op(
            "clean_google_sheet_text",
            "clean_text",
            description="Trim extra spaces, or split one column into several.",
            tags=(LAYOUT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "split_at": _p(
                    "string", "Separator, or auto. Omit to trim spaces.", ","
                ),
            },
        ),
    ]


def _format() -> List[Operation]:
    look = {
        "bold": _p("boolean", "Bold.", True),
        "italic": _p("boolean", "Italic.", False),
        "strikethrough": _p("boolean", "Struck through.", False),
        "color": _p("string", f"Text: {_COLOR}", "#ffffff"),
        "background": _p("string", f"Fill: {_COLOR}", "light blue"),
    }
    return [
        client_op(
            "format_google_sheet_range",
            "format_cells",
            description="Set fonts, colors, number formats, alignment and borders.",
            tags=(FORMAT, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGES,
                **look,
                "underline": _p("boolean", "Underlined.", False),
                "font": _p("string", "Font.", "Roboto"),
                "font_size": _p("integer", "Size.", 11),
                "number_format": _p(
                    "string",
                    "number, integer, percent, currency, date, time, datetime, text, a "
                    "currency code, or a pattern.",
                    "$#,##0.00",
                ),
                "align": _p("string", "left, center or right.", "center"),
                "vertical_align": _p("string", "top, middle or bottom.", "middle"),
                "wrap": _p("string", "wrap, clip or overflow.", "wrap"),
                "borders": _p(
                    "string",
                    "all, outer, inner, top, bottom, left, right or none.",
                    "all",
                ),
                "border_style": _p(
                    "string", "thin, medium, thick, dotted, dashed or double.", "thin"
                ),
                "border_color": _p("string", _COLOR, "gray"),
                "clear": _p("boolean", "Remove the old format first.", False),
            },
        ),
        client_op(
            "add_google_sheet_conditional_format",
            "add_conditional_format",
            description="Color cells that meet a condition, or shade them by value.",
            tags=(FORMAT, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGES,
                "op": _OP,
                "value": _VALUE,
                **look,
                "color_scale": _p(
                    "array",
                    "Two or three colors, low to high, instead of a condition.",
                    ["light red", "white", "light green"],
                ),
            },
        ),
        client_op(
            "clear_google_sheet_conditional_formats",
            "clear_conditional_formats",
            description="Remove all conditional formats of a sheet.",
            tags=(FORMAT,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, **_SHEET},
        ),
        client_op(
            "set_google_sheet_banding",
            "set_banding",
            description="Give rows alternating colors.",
            tags=(FORMAT,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "header_color": _p("string", _COLOR, "blue"),
                "colors": _p("array", "Two colors.", ["white", "light gray"]),
                "remove": _p("boolean", "Take the colors away.", False),
            },
        ),
    ]


def _data() -> List[Operation]:
    return [
        client_op(
            "set_google_sheet_validation",
            "set_validation",
            description="Add dropdowns, checkboxes or limits on what may be typed.",
            tags=(DATA, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "kind": _p(
                    "string",
                    "dropdown, checkbox, date, email, url, condition, or none to "
                    "remove.",
                    "dropdown",
                    True,
                ),
                "choices": _p("array", "Choices of a dropdown.", ["Open", "Won"]),
                "choices_range": _p("string", "Or cells with them.", "Lists!A2:A"),
                "op": _OP,
                "value": _VALUE,
                "reject": _p("boolean", "Refuse others (default true).", True),
                "help_text": _p("string", "Hint for the user.", "Pick a status"),
                "several": _p("boolean", "Allow more than one choice.", False),
            },
        ),
        client_op(
            "set_google_sheet_filter",
            "set_filter",
            description="Filter a sheet for everyone, or save a named filter view.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "show": _p(
                    "object",
                    "One condition per column: a value or {op: value}.",
                    {"Amount": {">": 100}},
                ),
                "hide": _p("object", "Values to hide.", {"Status": ["Lost"]}),
                "view": _p("string", "Name of a filter view.", "Big deals"),
                "remove": _p("boolean", "Remove the filter or view.", False),
            },
        ),
        client_op(
            "create_google_sheet_table",
            "create_table",
            description="Turn a range with headings into a table with column types.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "name": _p("string", "Name of the table.", "Deals", True),
                "types": _p(
                    "object",
                    "By column: text, number, currency, percent, date, time, datetime, "
                    "checkbox, or a list of choices.",
                    {"Amount": "currency", "Status": ["Open", "Won"]},
                ),
            },
        ),
        client_op(
            "delete_google_sheet_table",
            "delete_table",
            description="Delete a table with its contents.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, "name": _p("string", "Table.", "Deals", True)},
        ),
        client_op(
            "set_google_sheet_named_range",
            "set_named_range",
            description="Name a range, for use in formulas.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "name": _p("string", "Name, without spaces.", "TaxRate", True),
                **_RANGE,
            },
        ),
        client_op(
            "delete_google_sheet_named_range",
            "delete_named_range",
            description="Remove the name of a range. The cells stay.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, "name": _p("string", "Name.", "TaxRate", True)},
        ),
        client_op(
            "protect_google_sheet_range",
            "protect_range",
            description="Lock cells so that only some people can change them.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **_RANGE,
                "editors": _p("array", "Who may still edit.", ["ben@acme.com"]),
                "warning_only": _p("boolean", "Only warn, for everyone.", False),
                "about": _p("string", "Why.", "Formulas"),
            },
        ),
        client_op(
            "unprotect_google_sheet_range",
            "unprotect_range",
            description="Unlock cells.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "protection_id": _p(
                    "integer", "Id from get_google_spreadsheet.", 1857464, True
                ),
            },
        ),
    ]


def _charts() -> List[Operation]:
    return [
        client_op(
            "create_google_sheet_pivot",
            "create_pivot",
            description="Create a pivot table that follows the data.",
            tags=(CHARTS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "source": _p("string", "Data with headings.", "Leads", True),
                "rows": _p("array", "Columns to group by.", ["Status"], True),
                "values": _p(
                    "array",
                    "Each: {column, function, name}. Functions: sum, count, "
                    "count_unique, average, min, max, median.",
                    [{"column": "Amount", "function": "sum"}],
                    True,
                ),
                "columns": _p("array", "Columns to spread across.", ["Month"]),
                "only": _p("object", "Keep only these values.", {"Region": ["Asia"]}),
                "to": _p("string", "Cell (default: a new sheet).", "Report!A1"),
            },
        ),
        client_op(
            "add_google_sheet_chart",
            "add_chart",
            description="Add a chart that follows the data.",
            tags=(CHARTS, MAIN),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "kind": _p(
                    "string",
                    "column, bar, line, area, scatter, combo, pie, donut, histogram or "
                    "number (one big total).",
                    "column",
                    True,
                ),
                "data": _p(
                    "string",
                    "Labels in the first column, values in the others.",
                    "Report!A1:C13",
                    True,
                ),
                "title": _p("string", "Title.", "Sales per month"),
                "x_title": _p("string", "Under the chart.", "Month"),
                "y_title": _p("string", "Beside the chart.", "USD"),
                "stacked": _p("boolean", "Stack the values.", False),
                "legend": _p(
                    "string", "bottom (default), top, left, right or none.", "bottom"
                ),
                "colors": _p("array", "Colors of the series.", ["#1a73e8"]),
                "at": _p("string", "Cell (default: beside the data).", "Report!F2"),
                "width": _p("integer", "Pixels (default 600).", 600),
                "height": _p("integer", "Pixels (default 371).", 371),
            },
        ),
        client_op(
            "delete_google_sheet_chart",
            "delete_chart",
            description="Delete a chart. The data stays.",
            tags=(CHARTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                **_BOOK,
                "chart_id": _p(
                    "integer", "Id from get_google_spreadsheet.", 1857464, True
                ),
            },
        ),
    ]


def _comments() -> List[Operation]:
    comment = {"comment_id": _p("string", "Comment id.", "AAAABK1a2b3", True)}
    return [
        client_op(
            "list_google_sheet_comments",
            "list_comments",
            description="Read the comments with their cells and answers.",
            tags=(COMMENTS,),
            input_schema={
                **_BOOK,
                "include_resolved": _p("boolean", "Also closed ones.", False),
            },
        ),
        client_op(
            "add_google_sheet_comment",
            "add_comment",
            description="Comment on a cell, or assign a task there.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                "cell": _p("string", "Cell.", "Leads!C5", True),
                "text": _p("string", "Comment.", "Is this number right?", True),
                "assign_to": _p("string", "Email of who should act.", "ben@acme.com"),
            },
        ),
        client_op(
            "reply_google_sheet_comment",
            "reply_comment",
            description="Answer a comment, and close or reopen it.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                **_BOOK,
                **comment,
                "text": _p("string", "Answer.", "Fixed."),
                "resolve": _p("boolean", "true closes, false reopens.", True),
            },
        ),
        client_op(
            "delete_google_sheet_comment",
            "delete_comment",
            description="Delete a comment the user wrote.",
            tags=(COMMENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={**_BOOK, **comment},
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_files(),
        *_values(),
        *_records(),
        *_tabs(),
        *_layout(),
        *_format(),
        *_data(),
        *_charts(),
        *_comments(),
    ]
