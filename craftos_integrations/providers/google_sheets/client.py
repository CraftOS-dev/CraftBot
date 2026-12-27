"""Google Sheets client: values, records, sheets, formats, charts, comments.

The Sheets API does the work inside a spreadsheet; the Drive API finds,
copies, exports, imports and shares the files (``_google_files.py``).

A spreadsheet may be given as a link, an id or its exact name. Cells are in
A1 notation with an optional sheet name (``Leads!A1:C10``); without one the
first visible sheet is meant. A *record* is a row seen through the header row:
``{"Name": "Ava", "Status": "Open"}``.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from .._google_api import GoogleApi, clean, compact, fail, ok
from .._google_common import GoogleApiClientMixin, GoogleCredential
from .._google_files import GoogleFiles, read_local, write_new
from ._cells import (
    a1,
    borders,
    box,
    cell_format,
    color,
    column_index,
    column_name,
    condition,
    grid_of,
    is_cells,
    line_range,
    listed,
    matcher,
    number,
    quote_sheet,
    split_range,
    typed,
    unbox,
    values_range,
)

logger = get_logger(__name__)

API = "https://sheets.googleapis.com/v4/spreadsheets"
_CHUNK = 5000  # rows per write
_PROPERTIES = "sheets.properties"
_EXPORTS = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".pdf": "application/pdf",
}
_IMPORTS = {
    ".xlsx": _EXPORTS[".xlsx"],
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
    ".ods": _EXPORTS[".ods"],
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
}
_SHOW = {"shown": "FORMATTED_VALUE", "raw": "UNFORMATTED_VALUE", "formulas": "FORMULA"}
_FUNCTIONS = {
    "sum": "SUM",
    "count": "COUNTA",
    "count_numbers": "COUNT",
    "count_unique": "COUNTUNIQUE",
    "average": "AVERAGE",
    "min": "MIN",
    "max": "MAX",
    "median": "MEDIAN",
}
_CHARTS = {
    "column": "COLUMN",
    "bar": "BAR",
    "line": "LINE",
    "area": "AREA",
    "scatter": "SCATTER",
    "combo": "COMBO",
}
_LEGENDS = {
    "bottom": "BOTTOM_LEGEND",
    "top": "TOP_LEGEND",
    "left": "LEFT_LEGEND",
    "right": "RIGHT_LEGEND",
    "none": "NO_LEGEND",
}
_PASTE = {
    "all": "PASTE_NORMAL",
    "values": "PASTE_VALUES",
    "formats": "PASTE_FORMAT",
    "formulas": "PASTE_FORMULA",
    "validation": "PASTE_DATA_VALIDATION",
    "conditional_formats": "PASTE_CONDITIONAL_FORMATTING",
}
_COLUMN_TYPES = {
    "text": "TEXT",
    "number": "DOUBLE",
    "currency": "CURRENCY",
    "percent": "PERCENT",
    "date": "DATE",
    "time": "TIME",
    "datetime": "DATE_TIME",
    "checkbox": "BOOLEAN",
    "dropdown": "DROPDOWN",
}

GOOGLE_SHEETS = IntegrationSpec(
    name="google_sheets",
    platform_id="google_sheets",
    cred_class=GoogleCredential,
    cred_file="google_sheets.json",
)


def pick_word(value: Any, words: Dict[str, str], what: str) -> str:
    text = str(value or "").strip().lower()
    if text not in words:
        raise ValueError(f"{what} is one of: {', '.join(words)}.")
    return words[text]


@register_client
class GoogleSheetsClient(
    GoogleFiles, GoogleApi, GoogleApiClientMixin, BasePlatformClient
):
    spec = GOOGLE_SHEETS
    PLATFORM_ID = GOOGLE_SHEETS.platform_id
    API_NAME = "Google Sheets API"
    DISPLAY_NAME = "Google Sheets"
    FILE_TYPE = "application/vnd.google-apps.spreadsheet"
    FILE_WORD = "spreadsheet"

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[GoogleCredential] = None

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Google Sheets has no messages.")

    # ── plumbing ─────────────────────────────────────────────────────

    def _get(self, book: str, fields: str, **params: Any) -> Dict[str, Any]:
        """Parts of a spreadsheet; an error becomes the action's message."""
        found = self._google(
            "GET", f"{API}/{book}", params={"fields": fields, **params}
        )
        if "error" in found:
            raise ValueError(found["error"])
        return found["result"]

    def _change(self, book: str, *requests: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Apply changes together: all of them or none."""
        done = self._google(
            "POST", f"{API}/{book}:batchUpdate", json={"requests": list(requests)}
        )
        if "error" in done:
            raise ValueError(done["error"])
        return done["result"].get("replies") or [{} for _ in requests]

    @staticmethod
    def _find_sheet(rows: List[Dict[str, Any]], name: Any) -> Dict[str, Any]:
        """A sheet's properties by name; without one, the first visible sheet."""
        sheets = [r["properties"] for r in rows]
        if name in (None, ""):
            for sheet in sheets:
                if not sheet.get("hidden") and sheet.get("sheetType") != "OBJECT":
                    return sheet
            return sheets[0]
        text = str(name).strip()
        for sheet in sheets:
            if sheet.get("title") == text:
                return sheet
        for sheet in sheets:
            if text.lower() in (
                str(sheet.get("title")).lower(),
                str(sheet.get("sheetId")),
            ):
                return sheet
        titles = ", ".join(str(s.get("title")) for s in sheets)
        raise ValueError(f"There is no sheet '{name}'. Sheets: {titles}.")

    def _sheet(self, book: str, name: Any = None) -> Dict[str, Any]:
        rows = self._get(book, _PROPERTIES).get("sheets") or []
        return self._find_sheet(rows, name)

    def _place(self, book: str, text: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """A range as a GridRange with the properties of its sheet. Names of
        sheets, named ranges and tables work too."""
        name, cells = split_range(text)
        about = self._get(book, f"{_PROPERTIES},namedRanges,sheets.tables(name,range)")
        rows = about.get("sheets") or []
        wanted = cells.lower()
        titles = [str(r["properties"].get("title")).lower() for r in rows]
        # A sheet may be called Q1, which reads as a cell too: the sheet wins.
        if name is None and cells and (wanted in titles or not is_cells(cells)):
            if wanted not in titles:
                named = [
                    (n.get("name"), n.get("range") or {})
                    for n in about.get("namedRanges") or []
                ] + [
                    (t.get("name"), t.get("range") or {})
                    for r in rows
                    for t in r.get("tables") or []
                ]
                for label, area in named:
                    if str(label).lower() == wanted:
                        sheet = self._find_sheet(rows, area.get("sheetId", 0))
                        return {"sheetId": sheet["sheetId"], **area}, sheet
            name, cells = cells, ""
        sheet = self._find_sheet(rows, name)
        grid = {"sheetId": sheet["sheetId"], **(box(cells) if cells else {})}
        return grid, sheet

    @staticmethod
    def _whole(grid: Dict[str, Any], sheet: Dict[str, Any]) -> Dict[str, Any]:
        """The same range with its open sides closed at the sheet's size."""
        size = sheet.get("gridProperties") or {}
        return {
            "sheetId": grid["sheetId"],
            "startRowIndex": grid.get("startRowIndex", 0),
            "endRowIndex": grid.get("endRowIndex", size.get("rowCount", 1000)),
            "startColumnIndex": grid.get("startColumnIndex", 0),
            "endColumnIndex": grid.get("endColumnIndex", size.get("columnCount", 26)),
        }

    def _values(
        self, book: str, ranges: List[str], show: str = "shown"
    ) -> List[Dict[str, Any]]:
        found = self._google(
            "GET",
            f"{API}/{book}/values:batchGet",
            params={
                "ranges": ranges,
                "valueRenderOption": pick_word(show, _SHOW, "show"),
                "dateTimeRenderOption": "FORMATTED_STRING",
            },
        )
        if "error" in found:
            raise ValueError(found["error"])
        return found["result"].get("valueRanges") or []

    def _put(
        self, book: str, parts: List[Dict[str, Any]], as_typed: bool = True
    ) -> Dict[str, Any]:
        done = self._google(
            "POST",
            f"{API}/{book}/values:batchUpdate",
            json={
                "valueInputOption": "USER_ENTERED" if as_typed else "RAW",
                "data": parts,
            },
        )
        if "error" in done:
            raise ValueError(done["error"])
        return done["result"]

    # ── files ────────────────────────────────────────────────────────

    def list_spreadsheets(
        self,
        search: Optional[str] = None,
        containing: Optional[str] = None,
        mine: bool = False,
        folder: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        return self._files(search, containing, mine, folder, limit, page)

    def get_spreadsheet(self, spreadsheet: str, first_rows: int = 3) -> Result:
        """What is in a spreadsheet: every sheet with its size, first rows,
        tables, charts, filters, protected and named ranges."""
        book = self._file_id(spreadsheet)
        about = self._get(
            book,
            "spreadsheetId,spreadsheetUrl,properties(title,locale,timeZone),"
            "namedRanges(name,range),sheets(properties,merges,"
            "charts(chartId,spec.title),tables(tableId,name,range),"
            "basicFilter.range,filterViews(title,range),"
            "protectedRanges(protectedRangeId,range,description,warningOnly),"
            "conditionalFormats.ranges,bandedRanges.range)",
        )
        rows = about.get("sheets") or []
        titles = {r["properties"]["sheetId"]: r["properties"]["title"] for r in rows}

        def where(area: Dict[str, Any]) -> str:
            return unbox(area, titles.get(area.get("sheetId", 0)))

        heads: Dict[str, Any] = {}
        grids = [
            t["properties"]["title"]
            for t in rows
            if t["properties"].get("sheetType", "GRID") == "GRID"
        ][:30]
        count = min(max(int(first_rows), 0), 20)
        if grids and count:
            sizes = {
                r["properties"]["title"]: r["properties"].get("gridProperties") or {}
                for r in rows
            }
            found = self._values(
                book,
                [
                    a1(t, f"1:{min(count, sizes[t].get('rowCount', count))}")
                    for t in grids
                ],
            )
            heads = {t: v.get("values") for t, v in zip(grids, found)}
        sheets = []
        for row in rows:
            about_sheet = row["properties"]
            size = about_sheet.get("gridProperties") or {}
            sheets.append(
                compact(
                    {
                        "name": about_sheet.get("title"),
                        "rows": size.get("rowCount"),
                        "columns": size.get("columnCount"),
                        "frozen_rows": size.get("frozenRowCount"),
                        "frozen_columns": size.get("frozenColumnCount"),
                        "hidden": about_sheet.get("hidden") or None,
                        "first_rows": heads.get(about_sheet.get("title")),
                        "tables": [
                            {
                                "name": t.get("name"),
                                "range": where(t.get("range") or {}),
                            }
                            for t in row.get("tables") or []
                        ],
                        "charts": [
                            compact(
                                {
                                    "id": c.get("chartId"),
                                    "title": (c.get("spec") or {}).get("title"),
                                }
                            )
                            for c in row.get("charts") or []
                        ],
                        "filter": where((row.get("basicFilter") or {}).get("range"))
                        if (row.get("basicFilter") or {}).get("range")
                        else None,
                        "filter_views": [
                            v.get("title") for v in row.get("filterViews") or []
                        ],
                        "protected": [
                            compact(
                                {
                                    "id": p.get("protectedRangeId"),
                                    "range": where(p.get("range") or {}),
                                    "about": p.get("description"),
                                    "warning_only": p.get("warningOnly") or None,
                                }
                            )
                            for p in row.get("protectedRanges") or []
                        ],
                        "conditional_formats": len(row.get("conditionalFormats") or [])
                        or None,
                        "merged": [where(m) for m in (row.get("merges") or [])[:20]],
                    }
                )
            )
        properties = about.get("properties") or {}
        return ok(
            compact(
                {
                    "id": about.get("spreadsheetId"),
                    "title": properties.get("title"),
                    "link": about.get("spreadsheetUrl"),
                    "locale": properties.get("locale"),
                    "time_zone": properties.get("timeZone"),
                    "sheets": sheets,
                    "named_ranges": {
                        n.get("name"): where(n.get("range") or {})
                        for n in about.get("namedRanges") or []
                    },
                }
            )
        )

    def create_spreadsheet(
        self,
        title: str,
        sheets: Optional[List[Dict[str, Any]]] = None,
        folder: Optional[str] = None,
    ) -> Result:
        wanted = listed(sheets) or [{"name": "Sheet1"}]
        about, data, requests = [], [], []
        for index, sheet in enumerate(wanted):
            if isinstance(sheet, str):
                sheet = {"name": sheet}
            name = str(sheet.get("name") or f"Sheet{index + 1}")
            header, rows = listed(sheet.get("header")), listed(sheet.get("rows"))
            cells = ([header] if header else []) + (grid_of(rows) if rows else [])
            width = max((len(r) for r in cells), default=0)
            about.append(
                {
                    "properties": {
                        "sheetId": index,
                        "title": name,
                        "gridProperties": {
                            "rowCount": max(len(cells) + 100, 1000),
                            "columnCount": max(width, 26),
                            **({"frozenRowCount": 1} if header else {}),
                        },
                    }
                }
            )
            if cells:
                data.append({"range": a1(name, "A1"), "values": cells})
            if header:
                requests.append(_bold_line(index))
        made = self._google(
            "POST",
            API,
            params={"fields": "spreadsheetId,spreadsheetUrl"},
            json={"properties": {"title": title}, "sheets": about},
        )
        if "error" in made:
            return made
        book = made["result"]["spreadsheetId"]
        out = {
            "id": book,
            "title": title,
            "link": made["result"].get("spreadsheetUrl"),
            "sheets": [s["properties"]["title"] for s in about],
        }
        # The file exists now, so a later problem is a note and not a failure.
        try:
            if data:
                self._put(book, data)
            if requests:
                self._change(book, *requests)
        except ValueError as e:
            out["note"] = f"Created, but not filled: {e}"
        if folder:
            moved = self._put_in_folder(book, folder)
            if "error" in moved:
                out["note"] = (
                    f"Created in My Drive, not in the folder: {moved['error']}"
                )
        return ok(out)

    def update_spreadsheet(
        self,
        spreadsheet: str,
        title: Optional[str] = None,
        locale: Optional[str] = None,
        time_zone: Optional[str] = None,
    ) -> Result:
        fields = clean({"title": title, "locale": locale, "timeZone": time_zone})
        if not fields:
            raise ValueError("Give a title, a locale or a time zone.")
        book = self._file_id(spreadsheet)
        self._change(
            book,
            {
                "updateSpreadsheetProperties": {
                    "properties": fields,
                    "fields": ",".join(fields),
                }
            },
        )
        return ok({"id": book, **fields})

    def copy_spreadsheet(
        self, spreadsheet: str, name: Optional[str] = None, folder: Optional[str] = None
    ) -> Result:
        return self._copy_file(self._file_id(spreadsheet), name, folder)

    def trash_spreadsheet(self, spreadsheet: str) -> Result:
        return self._trash_file(self._file_id(spreadsheet))

    def share_spreadsheet(
        self,
        spreadsheet: str,
        who: Optional[str] = None,
        role: str = "viewer",
        notify: bool = True,
        message: Optional[str] = None,
    ) -> Result:
        return self._share_file(self._file_id(spreadsheet), who, role, notify, message)

    def export_spreadsheet(
        self, spreadsheet: str, file: str, sheet: Optional[str] = None
    ) -> Result:
        """Whole spreadsheets as .xlsx, .ods or .pdf; one sheet as .csv or .tsv."""
        kind = Path(file).suffix.lower()
        book = self._file_id(spreadsheet)
        if kind in (".csv", ".tsv"):
            title = self._sheet(book, sheet)["title"]
            rows = self._values(book, [quote_sheet(title)])[0].get("values") or []
            out = io.StringIO(newline="")
            csv.writer(out, delimiter="\t" if kind == ".tsv" else ",").writerows(rows)
            data = out.getvalue().encode("utf-8-sig")
            return ok(
                {"file": write_new(file, data), "sheet": title, "rows": len(rows)}
            )
        if kind not in _EXPORTS:
            raise ValueError("The file ends in .xlsx, .ods, .pdf, .csv or .tsv.")
        if sheet:
            raise ValueError("One sheet alone can be saved as .csv or .tsv.")
        if Path(file).expanduser().exists():
            raise ValueError(f"{file} exists already. Choose another name.")
        found = self._export_bytes(book, _EXPORTS[kind])
        if "error" in found:
            return found
        return ok(
            {"file": write_new(file, found["result"]), "bytes": len(found["result"])}
        )

    def import_file(
        self, file: str, name: Optional[str] = None, folder: Optional[str] = None
    ) -> Result:
        source = Path(file).expanduser()
        kind = _IMPORTS.get(source.suffix.lower())
        if not kind:
            raise ValueError(f"The file must be one of: {', '.join(_IMPORTS)}.")
        return self._import_bytes(read_local(file), kind, name or source.stem, folder)

    # ── values ───────────────────────────────────────────────────────

    def read_values(
        self,
        spreadsheet: str,
        ranges: List[str],
        show: str = "shown",
        max_rows: int = 500,
    ) -> Result:
        book = self._file_id(spreadsheet)
        wanted = [values_range(r) for r in listed(ranges)]
        if not wanted:
            raise ValueError("Give at least one range.")
        most = min(max(int(max_rows), 1), 10_000)
        out = []
        for part in self._values(book, wanted, show):
            rows = part.get("values") or []
            item: Dict[str, Any] = {"range": part.get("range"), "values": rows[:most]}
            if len(rows) > most:
                item["note"] = f"The first {most} of {len(rows)} rows."
            out.append(item)
        return ok({"ranges": out} if len(out) != 1 else out[0])

    def write_values(
        self,
        spreadsheet: str,
        range: str,
        rows: List[List[Any]],
        as_typed: bool = True,
        more: Optional[List[Dict[str, Any]]] = None,
    ) -> Result:
        book = self._file_id(spreadsheet)
        parts = [{"range": range, "rows": rows}, *listed(more)]
        done = self._put(
            book,
            [
                {
                    "range": self._corner(values_range(p.get("range"))),
                    "values": grid_of(p.get("rows"), as_typed),
                }
                for p in parts
            ],
            as_typed,
        )
        return ok(
            {
                "cells": done.get("totalUpdatedCells"),
                "ranges": [r.get("updatedRange") for r in done.get("responses") or []],
            }
        )

    @staticmethod
    def _corner(text: str) -> str:
        """Writing starts at the range's first cell, so the rows decide the
        size; a sheet name alone means its cell A1."""
        name, cells = split_range(text)
        if name is None and not is_cells(cells):
            return f"{cells}!A1" if cells.startswith("'") else cells
        if is_cells(cells) and all(re.search(r"\d", p) for p in cells.split(":")):
            first = cells.split(":")[0]
            if re.search(r"[A-Za-z]", first):
                cells = first
        return a1(name, cells) if name else cells

    def clear_values(self, spreadsheet: str, ranges: List[str]) -> Result:
        book = self._file_id(spreadsheet)
        wanted = [values_range(r) for r in listed(ranges)]
        if not wanted:
            raise ValueError("Give at least one range.")
        done = self._google(
            "POST", f"{API}/{book}/values:batchClear", json={"ranges": wanted}
        )
        if "error" in done:
            return done
        return ok({"cleared": done["result"].get("clearedRanges")})

    def find_cells(
        self,
        spreadsheet: str,
        text: str,
        sheet: Optional[str] = None,
        whole_cell: bool = False,
        regex: bool = False,
        in_formulas: bool = False,
        limit: int = 50,
    ) -> Result:
        book = self._file_id(spreadsheet)
        rows = self._get(book, _PROPERTIES).get("sheets") or []
        if sheet:
            titles = [self._find_sheet(rows, sheet)["title"]]
        else:
            titles = [
                r["properties"]["title"]
                for r in rows
                if r["properties"].get("sheetType", "GRID") == "GRID"
            ]
        pattern = text if regex else re.escape(str(text))
        try:
            search = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            raise ValueError(f"The search pattern is not valid: {e}.") from None
        test = search.fullmatch if whole_cell else search.search
        found = self._values(
            book,
            [quote_sheet(t) for t in titles],
            "formulas" if in_formulas else "shown",
        )
        hits = [
            {"cell": a1(title, f"{column_name(c)}{r}"), "value": value}
            for title, part in zip(titles, found)
            for r, row in enumerate(part.get("values") or [], 1)
            for c, value in enumerate(row)
            if value != "" and test(str(value))
        ]
        most = min(max(int(limit), 1), 1000)
        return ok({"found": len(hits), "cells": hits[:most]})

    def replace_text(
        self,
        spreadsheet: str,
        find: str,
        replacement: str,
        range: Optional[str] = None,
        whole_cell: bool = False,
        match_case: bool = False,
        regex: bool = False,
        in_formulas: bool = False,
    ) -> Result:
        book = self._file_id(spreadsheet)
        if not find:
            raise ValueError("Say what to replace.")
        where: Dict[str, Any] = {"allSheets": True}
        if range:
            grid, _sheet = self._place(book, range)
            where = {"range": grid} if len(grid) > 1 else {"sheetId": grid["sheetId"]}
        reply = (
            self._change(
                book,
                {
                    "findReplace": {
                        "find": find,
                        "replacement": replacement,
                        "matchEntireCell": whole_cell,
                        "matchCase": match_case,
                        "searchByRegex": regex,
                        "includeFormulas": in_formulas,
                        **where,
                    }
                },
            )[0].get("findReplace")
            or {}
        )
        return ok(
            {
                "replaced": reply.get("occurrencesChanged", 0),
                "cells": reply.get("valuesChanged", 0)
                + reply.get("formulasChanged", 0),
                "sheets": reply.get("sheetsChanged", 0),
            }
        )

    def import_csv(
        self,
        spreadsheet: str,
        file: str,
        sheet: Optional[str] = None,
        mode: str = "new",
        delimiter: Optional[str] = None,
    ) -> Result:
        """A local CSV into a new sheet, over a sheet, or below its rows."""
        if mode not in ("new", "replace", "append"):
            raise ValueError("mode is new, replace or append.")
        text = read_local(file).decode("utf-8-sig", errors="replace")
        if not delimiter:
            try:
                delimiter = csv.Sniffer().sniff(text[:20_000], ",;\t|").delimiter
            except csv.Error:
                delimiter = "\t" if file.lower().endswith(".tsv") else ","
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if r]
        if not rows:
            raise ValueError("The file has no rows.")
        width = max(len(r) for r in rows)
        book = self._file_id(spreadsheet)
        start = 1
        if mode == "new":
            title = sheet or Path(file).stem[:90]
            size = {"rowCount": len(rows) + 1, "columnCount": width}
            self._change(
                book,
                {"addSheet": {"properties": {"title": title, "gridProperties": size}}},
            )
        else:
            about = self._sheet(book, sheet)
            title, size = about["title"], about.get("gridProperties") or {}
            if mode == "replace":
                self.clear_values(book, [quote_sheet(title)])
            else:
                old = self._values(book, [quote_sheet(title)])[0].get("values") or []
                start = len(old) + 1
                if old and [str(c) for c in rows[0]] == [str(c) for c in old[0]]:
                    rows = rows[1:]  # the same header again
            grow = {
                "rowCount": max(size.get("rowCount", 0), start + len(rows)),
                "columnCount": max(size.get("columnCount", 0), width),
            }
            self._change(
                book,
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": about["sheetId"],
                            "gridProperties": grow,
                        },
                        "fields": "gridProperties(rowCount,columnCount)",
                    }
                },
            )
        for first in _steps(len(rows), _CHUNK):
            part = rows[first : first + _CHUNK]
            self._put(
                book,
                [
                    {
                        "range": a1(title, f"A{start + first}"),
                        "values": [[typed(v, formulas=False) for v in r] for r in part],
                    }
                ],
            )
        return ok({"sheet": title, "rows": len(rows), "columns": width})

    # ── records ──────────────────────────────────────────────────────

    def _records(
        self, book: str, sheet: Optional[str], header_row: int, show: str = "raw"
    ) -> Tuple[str, List[str], List[List[Any]]]:
        """A sheet's name, its header, and the rows below the header."""
        about = self._sheet(book, sheet)
        title = about["title"]
        first = max(int(header_row), 1)
        last = max((about.get("gridProperties") or {}).get("rowCount", 1000), first)
        rows = self._values(book, [a1(title, f"{first}:{last}")], show)[0].get("values")
        if not rows:
            return title, [], []
        return title, [str(h).strip() for h in rows[0]], rows[1:]

    @staticmethod
    def _column(header: List[str], sheet: str) -> Callable[[str], int]:
        """Finds a column by its heading, or by its letter."""
        lower = [h.lower() for h in header]

        def find(name: str) -> int:
            text = str(name).strip()
            if text.lower() in lower:
                return lower.index(text.lower())
            if re.fullmatch(r"[A-Z]{1,2}", text) and column_index(text) < len(header):
                return column_index(text)
            raise ValueError(
                f"'{sheet}' has no column '{name}'. Columns: "
                f"{', '.join(h for h in header if h) or 'none'}."
            )

        return find

    def read_records(
        self,
        spreadsheet: str,
        sheet: Optional[str] = None,
        where: Optional[Dict[str, Any]] = None,
        columns: Optional[List[str]] = None,
        sort_by: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        header_row: int = 1,
    ) -> Result:
        """Rows as objects, each with its row number in ``_row``."""
        book = self._file_id(spreadsheet)
        title, header, rows = self._records(book, sheet, header_row)
        find = self._column(header, title)
        test = matcher(where, find)
        wanted = [find(c) for c in listed(columns)] or [
            i for i, h in enumerate(header) if h
        ]
        hits = [
            (max(int(header_row), 1) + n, row)
            for n, row in enumerate(rows, 1)
            if any(c != "" for c in row) and test(row)
        ]
        if sort_by:
            down = str(sort_by).startswith("-")
            index = find(str(sort_by).lstrip("-"))

            def key(hit: Tuple[int, List[Any]]) -> Tuple[int, float, str]:
                cell = hit[1][index] if index < len(hit[1]) else ""
                value = number(cell)
                return (0, value, "") if value is not None else (1, 0.0, str(cell))

            hits.sort(key=key, reverse=down)
        limit, offset = min(max(int(limit), 1), 2000), max(int(offset), 0)
        out: Dict[str, Any] = {
            "sheet": title,
            "columns": [h for h in header if h],
            "matching": len(hits),
            "records": [
                {
                    "_row": line,
                    **{header[i]: row[i] for i in wanted if i < len(row)},
                }
                for line, row in hits[offset : offset + limit]
            ],
        }
        if offset + limit < len(hits):
            out["next_offset"] = offset + limit
        return ok(out)

    def summarize_records(
        self,
        spreadsheet: str,
        values: List[Dict[str, Any]],
        group_by: Optional[List[str]] = None,
        where: Optional[Dict[str, Any]] = None,
        sheet: Optional[str] = None,
        header_row: int = 1,
        limit: int = 100,
    ) -> Result:
        """Sums, counts and averages, exact and without reading every row."""
        book = self._file_id(spreadsheet)
        title, header, rows = self._records(book, sheet, header_row)
        find = self._column(header, title)
        test = matcher(where, find)
        groups = [find(g) for g in listed(group_by)]
        asked = []
        for value in listed(values):
            name = value.get("function", "sum") if isinstance(value, dict) else "sum"
            column = value.get("column") if isinstance(value, dict) else value
            pick_word(name, _FUNCTIONS, "function")
            if not column and name != "count":
                raise ValueError(f"{name} needs a column.")
            index = find(column) if column else None
            asked.append((name, index, f"{name} of {column}" if column else "rows"))
        if not asked:
            raise ValueError("Give at least one value to work out.")
        buckets: Dict[Tuple[Any, ...], List[List[Any]]] = {}
        for row in rows:
            if any(c != "" for c in row) and test(row):
                key = tuple(str(row[i]) if i < len(row) else "" for i in groups)
                buckets.setdefault(key, []).append(row)
        out = []
        for key, members in buckets.items():
            line = {header[i]: k for i, k in zip(groups, key)}
            for name, index, label in asked:
                line[label] = _work_out(name, index, members)
            out.append(line)
        first = asked[0][2]
        out.sort(key=lambda r: -(number(r[first]) or 0))
        return ok(
            {
                "sheet": title,
                "rows_used": sum(len(m) for m in buckets.values()),
                "groups": len(out),
                "result": out[: min(max(int(limit), 1), 2000)],
            }
        )

    def append_records(
        self,
        spreadsheet: str,
        rows: List[Any],
        sheet: Optional[str] = None,
        as_typed: bool = True,
        header_row: int = 1,
    ) -> Result:
        """Add rows below the last one: lists of cells, or objects by heading."""
        book = self._file_id(spreadsheet)
        wanted = listed(rows)
        if not wanted:
            raise ValueError("Give at least one row.")
        added: List[str] = []
        if all(isinstance(r, dict) for r in wanted):
            title, header, _old = self._records(book, sheet, header_row)
            keys = list(dict.fromkeys(k for r in wanted for k in r if k != "_row"))
            if not header:
                header = [str(k) for k in keys]
                self._put(
                    book,
                    [{"range": a1(title, f"A{header_row}"), "values": [header]}],
                )
                added = header
            find = self._column(header, title)
            places = {k: find(k) for k in keys}
            cells = []
            for record in wanted:
                line: List[Any] = [None] * len(header)
                for key, value in record.items():
                    if key != "_row":
                        line[places[key]] = typed(value) if as_typed else value
                cells.append(line)
            target = a1(title, f"A{header_row}:{column_name(len(header) - 1)}")
        else:
            cells = grid_of(wanted, as_typed)
            target = quote_sheet(self._sheet(book, sheet)["title"])
        # None would skip a cell; a new row has nothing to keep, so send blanks.
        cells = [["" if v is None else v for v in r] for r in cells]
        done = self._google(
            "POST",
            f"{API}/{book}/values/{quote(target, safe='')}:append",
            params={
                "valueInputOption": "USER_ENTERED" if as_typed else "RAW",
                "insertDataOption": "INSERT_ROWS",
            },
            json={"values": cells},
        )
        if "error" in done:
            return done
        updates = done["result"].get("updates") or {}
        return ok(
            compact(
                {
                    "added_rows": len(cells),
                    "range": updates.get("updatedRange"),
                    "header_written": added,
                }
            )
        )

    def update_records(
        self,
        spreadsheet: str,
        where: Dict[str, Any],
        set: Dict[str, Any],
        sheet: Optional[str] = None,
        header_row: int = 1,
    ) -> Result:
        """Set columns in every row that matches."""
        if not where or not set:
            raise ValueError("Say which rows (where) and what to change (set).")
        book = self._file_id(spreadsheet)
        title, header, rows = self._records(book, sheet, header_row)
        find = self._column(header, title)
        test = matcher(where, find)
        cells = [(find(k), typed(v)) for k, v in set.items()]
        first = max(int(header_row), 1)
        lines = [first + n for n, row in enumerate(rows, 1) if test(row)]
        self._write_cells(
            book, title, [(line, i, v) for line in lines for i, v in cells]
        )
        return ok({"sheet": title, "updated_rows": len(lines), "rows": lines[:200]})

    def _write_cells(
        self, book: str, title: str, cells: List[Tuple[int, int, Any]]
    ) -> None:
        for first in _steps(len(cells), _CHUNK):
            self._put(
                book,
                [
                    {
                        "range": a1(title, f"{column_name(column)}{line}"),
                        "values": [["" if value is None else value]],
                    }
                    for line, column, value in cells[first : first + _CHUNK]
                ],
            )

    def upsert_records(
        self,
        spreadsheet: str,
        key: str,
        records: List[Dict[str, Any]],
        sheet: Optional[str] = None,
        header_row: int = 1,
    ) -> Result:
        """Update the rows whose key matches, and add the others."""
        wanted = [r for r in listed(records) if isinstance(r, dict)]
        if not wanted:
            raise ValueError("Give at least one record.")
        book = self._file_id(spreadsheet)
        title, header, rows = self._records(book, sheet, header_row)
        if not header:
            return self.append_records(book, wanted, title, True, header_row)
        find = self._column(header, title)
        place = find(key)
        first = max(int(header_row), 1)
        known: Dict[str, int] = {}
        for n, row in enumerate(rows, 1):
            text = str(row[place]).strip().lower() if place < len(row) else ""
            if text:
                known.setdefault(text, first + n)
        cells, new = [], []
        for record in wanted:
            named = {find(k): v for k, v in record.items() if k != "_row"}
            text = str(named.get(place) or "").strip().lower()
            if not text:
                raise ValueError(f"Every record needs a value for '{key}'.")
            if text in known:
                cells += [(known[text], i, typed(v)) for i, v in named.items()]
            else:
                new.append(record)
        self._write_cells(book, title, cells)
        if new:
            added = self.append_records(book, new, title, True, header_row)
            if "error" in added:
                return added
        return ok(
            {"sheet": title, "updated": len(wanted) - len(new), "added": len(new)}
        )

    def delete_records(
        self,
        spreadsheet: str,
        where: Dict[str, Any],
        sheet: Optional[str] = None,
        header_row: int = 1,
    ) -> Result:
        if not where:
            raise ValueError("Say which rows to delete (where).")
        book = self._file_id(spreadsheet)
        about = self._sheet(book, sheet)
        title, header, rows = self._records(book, about["title"], header_row)
        test = matcher(where, self._column(header, title))
        first = max(int(header_row), 1)
        lines = [first + n for n, row in enumerate(rows, 1) if test(row)]
        # From the bottom up, so the numbers of the rows above stay right.
        spans: List[List[int]] = []
        for line in lines:
            if spans and spans[-1][1] == line - 1:
                spans[-1][1] = line
            else:
                spans.append([line, line])
        if spans:
            self._change(
                book,
                *(
                    {
                        "deleteDimension": {
                            "range": {
                                "sheetId": about["sheetId"],
                                "dimension": "ROWS",
                                "startIndex": low - 1,
                                "endIndex": high,
                            }
                        }
                    }
                    for low, high in reversed(spans)
                ),
            )
        return ok({"sheet": title, "deleted_rows": len(lines)})

    # ── sheets (tabs) ────────────────────────────────────────────────

    def add_sheet(
        self,
        spreadsheet: str,
        name: str,
        header: Optional[List[str]] = None,
        rows: int = 1000,
        columns: int = 26,
        position: Optional[int] = None,
    ) -> Result:
        book = self._file_id(spreadsheet)
        size: Dict[str, Any] = {"rowCount": int(rows), "columnCount": int(columns)}
        if listed(header):
            size["frozenRowCount"] = 1
            size["columnCount"] = max(int(columns), len(listed(header)))
        made = self._change(
            book,
            {
                "addSheet": {
                    "properties": clean(
                        {
                            "title": name,
                            "gridProperties": size,
                            "index": None if position is None else int(position) - 1,
                        }
                    )
                }
            },
        )[0]
        about = (made.get("addSheet") or {}).get("properties") or {}
        if listed(header):
            self._put(book, [{"range": a1(name, "A1"), "values": [listed(header)]}])
            self._change(book, _bold_line(about.get("sheetId", 0)))
        return ok({"name": about.get("title", name), "sheet_id": about.get("sheetId")})

    def update_sheet(
        self,
        spreadsheet: str,
        sheet: str,
        name: Optional[str] = None,
        color: Optional[str] = None,
        hidden: Optional[bool] = None,
        position: Optional[int] = None,
        frozen_rows: Optional[int] = None,
        frozen_columns: Optional[int] = None,
        rows: Optional[int] = None,
        columns: Optional[int] = None,
        gridlines: Optional[bool] = None,
    ) -> Result:
        book = self._file_id(spreadsheet)
        about = self._sheet(book, sheet)
        size = clean(
            {
                "frozenRowCount": frozen_rows,
                "frozenColumnCount": frozen_columns,
                "rowCount": rows,
                "columnCount": columns,
                "hideGridlines": None if gridlines is None else not gridlines,
            }
        )
        fields = clean(
            {
                "title": name,
                "hidden": hidden,
                "tabColorStyle": _ink(color),
                "index": None if position is None else int(position) - 1,
            }
        )
        if not fields and not size:
            raise ValueError("Give at least one thing to change.")
        self._change(
            book,
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": about["sheetId"],
                        **fields,
                        **({"gridProperties": size} if size else {}),
                    },
                    "fields": ",".join(
                        [*fields, *(f"gridProperties.{k}" for k in size)]
                    ),
                }
            },
        )
        return ok({"sheet": name or about["title"], "changed": [*fields, *size]})

    def duplicate_sheet(
        self,
        spreadsheet: str,
        sheet: str,
        name: Optional[str] = None,
        to_spreadsheet: Optional[str] = None,
    ) -> Result:
        """A copy in the same spreadsheet, or in another one."""
        book = self._file_id(spreadsheet)
        about = self._sheet(book, sheet)
        if not to_spreadsheet:
            made = self._change(
                book,
                {
                    "duplicateSheet": clean(
                        {
                            "sourceSheetId": about["sheetId"],
                            "insertSheetIndex": about.get("index", 0) + 1,
                            "newSheetName": name,
                        }
                    )
                },
            )[0]
            copy = (made.get("duplicateSheet") or {}).get("properties") or {}
            return ok({"spreadsheet_id": book, "name": copy.get("title", name)})
        other = self._file_id(to_spreadsheet)
        done = self._google(
            "POST",
            f"{API}/{book}/sheets/{about['sheetId']}:copyTo",
            json={"destinationSpreadsheetId": other},
        )
        if "error" in done:
            return done
        title = done["result"].get("title")
        if name:  # Google calls it "Copy of ..."
            self._change(
                other,
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": done["result"].get("sheetId", 0),
                            "title": name,
                        },
                        "fields": "title",
                    }
                },
            )
        return ok({"spreadsheet_id": other, "name": name or title})

    def delete_sheet(self, spreadsheet: str, sheet: str) -> Result:
        book = self._file_id(spreadsheet)
        about = self._sheet(book, sheet)
        self._change(book, {"deleteSheet": {"sheetId": about["sheetId"]}})
        return ok({"deleted": about["title"]})

    # ── rows, columns and blocks of cells ────────────────────────────

    def _lines(self, book: str, text: str) -> Dict[str, Any]:
        grid, _sheet = self._place(book, text)
        return line_range(grid)

    def insert_lines(self, spreadsheet: str, range: str) -> Result:
        """Empty rows or columns that take the place of the ones named."""
        book = self._file_id(spreadsheet)
        lines = self._lines(book, range)
        self._change(
            book,
            {
                "insertDimension": {
                    "range": lines,
                    "inheritFromBefore": lines["startIndex"] > 0,
                }
            },
        )
        return ok({"inserted": lines["endIndex"] - lines["startIndex"]})

    def delete_lines(self, spreadsheet: str, range: str) -> Result:
        book = self._file_id(spreadsheet)
        lines = self._lines(book, range)
        self._change(book, {"deleteDimension": {"range": lines}})
        return ok({"deleted": lines["endIndex"] - lines["startIndex"]})

    def move_lines(self, spreadsheet: str, range: str, before: str) -> Result:
        book = self._file_id(spreadsheet)
        lines = self._lines(book, range)
        text = str(before).strip()
        rows = lines["dimension"] == "ROWS"
        if not re.fullmatch(r"\d+" if rows else r"[A-Za-z]{1,3}", text):
            raise ValueError(
                "before is a row number for rows, or a column letter for columns."
            )
        self._change(
            book,
            {
                "moveDimension": {
                    "source": lines,
                    "destinationIndex": int(text) - 1 if rows else column_index(text),
                }
            },
        )
        return ok({"moved": lines["endIndex"] - lines["startIndex"], "before": before})

    def size_lines(
        self,
        spreadsheet: str,
        range: str,
        pixels: Optional[int] = None,
        fit: bool = False,
        hidden: Optional[bool] = None,
    ) -> Result:
        book = self._file_id(spreadsheet)
        lines = self._lines(book, range)
        fields = clean({"pixelSize": pixels, "hiddenByUser": hidden})
        requests: List[Dict[str, Any]] = []
        if fields:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": lines,
                        "properties": fields,
                        "fields": ",".join(fields),
                    }
                }
            )
        if fit:
            requests.append({"autoResizeDimensions": {"dimensions": lines}})
        if not requests:
            raise ValueError("Give pixels, fit or hidden.")
        self._change(book, *requests)
        return ok({"changed": lines["endIndex"] - lines["startIndex"]})

    def _named_columns(
        self, book: str, grid: Dict[str, Any], sheet: Dict[str, Any], names: Any
    ) -> List[Tuple[int, str]]:
        """Columns by heading or letter, as indexes in the sheet. The heading
        is looked up in the range's first row."""
        if not listed(names):
            return []
        edge = grid.get("startColumnIndex", 0)
        row = self._first_row(book, grid, sheet)
        header = [str(h).strip().lower() for h in row]
        out = []
        for name in listed(names):
            text = str(name).lstrip("-").strip()
            if text.lower() in header:
                out.append((edge + header.index(text.lower()), str(name)))
            elif re.fullmatch(r"[A-Z]{1,3}", text):
                out.append((column_index(text), str(name)))
            else:
                raise ValueError(
                    f"There is no column '{text}'. Columns: "
                    f"{', '.join(str(h) for h in row if h) or 'none'}."
                )
        return out

    def _first_row(
        self, book: str, grid: Dict[str, Any], sheet: Dict[str, Any]
    ) -> List[Any]:
        area = self._whole(grid, sheet)
        line = {**area, "endRowIndex": area["startRowIndex"] + 1}
        return (
            self._values(book, [unbox(line, sheet["title"])])[0].get("values") or [[]]
        )[0]

    def sort_rows(
        self, spreadsheet: str, range: str, by: List[str], has_header: bool = True
    ) -> Result:
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        columns = self._named_columns(book, grid, sheet, by)
        if not columns:
            raise ValueError("Say which column to sort by.")
        if has_header:
            grid = {**grid, "startRowIndex": grid.get("startRowIndex", 0) + 1}
        self._change(
            book,
            {
                "sortRange": {
                    "range": grid,
                    "sortSpecs": [
                        {
                            "dimensionIndex": index,
                            "sortOrder": "DESCENDING"
                            if name.startswith("-")
                            else "ASCENDING",
                        }
                        for index, name in columns
                    ],
                }
            },
        )
        return ok({"sorted": unbox(grid, sheet["title"]), "by": listed(by)})

    def copy_cells(
        self,
        spreadsheet: str,
        source: str,
        to: str,
        what: str = "all",
        move: bool = False,
        transpose: bool = False,
    ) -> Result:
        book = self._file_id(spreadsheet)
        kind = pick_word(what, _PASTE, "what")
        start, _sheet = self._place(book, source)
        end, sheet = self._place(book, to)
        if move:
            if transpose:
                raise ValueError("Cells that are moved keep their direction.")
            request = {
                "cutPaste": {
                    "source": start,
                    "destination": {
                        "sheetId": end["sheetId"],
                        "rowIndex": end.get("startRowIndex", 0),
                        "columnIndex": end.get("startColumnIndex", 0),
                    },
                    "pasteType": kind,
                }
            }
        else:
            request = {
                "copyPaste": {
                    "source": start,
                    "destination": end,
                    "pasteType": kind,
                    "pasteOrientation": "TRANSPOSE" if transpose else "NORMAL",
                }
            }
        self._change(book, request)
        return ok({"to": unbox(end, sheet["title"]), "moved": move})

    def fill_cells(
        self, spreadsheet: str, source: str, rows: int = 0, columns: int = 0
    ) -> Result:
        """Continue a series or a formula down (or up), or right (or left)."""
        if bool(rows) == bool(columns):
            raise ValueError("Give rows or columns, one of the two.")
        book = self._file_id(spreadsheet)
        grid, _sheet = self._place(book, source)
        self._change(
            book,
            {
                "autoFill": {
                    "useAlternateSeries": False,
                    "sourceAndDestination": {
                        "source": grid,
                        "dimension": "ROWS" if rows else "COLUMNS",
                        "fillLength": int(rows or columns),
                    },
                }
            },
        )
        return ok({"filled": abs(int(rows or columns))})

    def merge_cells(self, spreadsheet: str, range: str, how: str = "all") -> Result:
        kinds = {"all": "MERGE_ALL", "rows": "MERGE_ROWS", "columns": "MERGE_COLUMNS"}
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        if how == "none":
            self._change(book, {"unmergeCells": {"range": grid}})
        else:
            kind = pick_word(how, {**kinds, "none": ""}, "how")
            self._change(book, {"mergeCells": {"range": grid, "mergeType": kind}})
        return ok({"range": unbox(grid, sheet["title"]), "merged": how != "none"})

    def remove_duplicates(
        self, spreadsheet: str, range: str, columns: Optional[List[str]] = None
    ) -> Result:
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        compared = [
            {
                "sheetId": grid["sheetId"],
                "dimension": "COLUMNS",
                "startIndex": index,
                "endIndex": index + 1,
            }
            for index, _name in self._named_columns(book, grid, sheet, columns)
        ]
        reply = (
            self._change(
                book,
                {
                    "deleteDuplicates": clean(
                        {"range": grid, "comparisonColumns": compared or None}
                    )
                },
            )[0].get("deleteDuplicates")
            or {}
        )
        return ok({"removed_rows": reply.get("duplicatesRemovedCount", 0)})

    def clean_text(
        self, spreadsheet: str, range: str, split_at: Optional[str] = None
    ) -> Result:
        """Trim spaces, or split one column at a separator."""
        book = self._file_id(spreadsheet)
        grid, _sheet = self._place(book, range)
        if split_at is None:
            reply = self._change(book, {"trimWhitespace": {"range": grid}})[0]
            done = reply.get("trimWhitespace") or {}
            return ok({"trimmed_cells": done.get("cellsChangedCount", 0)})
        known = {",": "COMMA", ";": "SEMICOLON", ".": "PERIOD", " ": "SPACE"}
        if split_at == "auto":
            how = {"delimiterType": "AUTODETECT"}
        elif split_at in known:
            how = {"delimiterType": known[split_at]}
        else:
            how = {"delimiterType": "CUSTOM", "delimiter": split_at}
        self._change(book, {"textToColumns": {"source": grid, **how}})
        return ok({"split": True})

    # ── looks ────────────────────────────────────────────────────────

    def format_cells(
        self,
        spreadsheet: str,
        ranges: List[str],
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        font: Optional[str] = None,
        font_size: Optional[int] = None,
        color: Optional[str] = None,
        background: Optional[str] = None,
        number_format: Optional[str] = None,
        align: Optional[str] = None,
        vertical_align: Optional[str] = None,
        wrap: Optional[str] = None,
        borders: Optional[str] = None,
        border_style: str = "thin",
        border_color: Optional[str] = None,
        clear: bool = False,
    ) -> Result:
        look, fields = cell_format(
            {
                "bold": bold,
                "italic": italic,
                "underline": underline,
                "strikethrough": strikethrough,
                "font": font,
                "font_size": font_size,
                "color": color,
                "background": background,
                "number_format": number_format,
                "align": align,
                "vertical_align": vertical_align,
                "wrap": wrap,
            }
        )
        book = self._file_id(spreadsheet)
        requests: List[Dict[str, Any]] = []
        for text in listed(ranges):
            grid, _sheet = self._place(book, text)
            if clear:
                requests.append(
                    {
                        "repeatCell": {
                            "range": grid,
                            "cell": {},
                            "fields": "userEnteredFormat",
                        }
                    }
                )
            if fields:
                requests.append(
                    {
                        "repeatCell": {
                            "range": grid,
                            "cell": {"userEnteredFormat": look},
                            "fields": f"userEnteredFormat({','.join(fields)})",
                        }
                    }
                )
            if borders:
                sides = _sides(borders, border_style, border_color)
                requests.append({"updateBorders": {"range": grid, **sides}})
        if not requests:
            raise ValueError("Give the ranges and at least one thing to change.")
        self._change(book, *requests)
        return ok({"formatted": listed(ranges)})

    def add_conditional_format(
        self,
        spreadsheet: str,
        ranges: List[str],
        op: Optional[str] = None,
        value: Any = None,
        background: Optional[str] = None,
        color: Optional[str] = None,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        color_scale: Optional[List[str]] = None,
    ) -> Result:
        """Color cells that meet a condition, or shade them by value."""
        book = self._file_id(spreadsheet)
        grids = [self._place(book, r)[0] for r in listed(ranges)]
        if not grids:
            raise ValueError("Give at least one range.")
        rule: Dict[str, Any] = {"ranges": grids}
        if listed(color_scale):
            inks = [_ink(c) for c in listed(color_scale)]
            if len(inks) not in (2, 3):
                raise ValueError("A color scale has 2 or 3 colors, low to high.")
            rule["gradientRule"] = {
                "minpoint": {"type": "MIN", "colorStyle": inks[0]},
                "maxpoint": {"type": "MAX", "colorStyle": inks[-1]},
                **(
                    {
                        "midpoint": {
                            "type": "PERCENTILE",
                            "value": "50",
                            "colorStyle": inks[1],
                        }
                    }
                    if len(inks) == 3
                    else {}
                ),
            }
        else:
            look, fields = cell_format(
                {
                    "background": background,
                    "color": color,
                    "bold": bold,
                    "italic": italic,
                    "strikethrough": strikethrough,
                }
            )
            if not fields:
                raise ValueError("Say how matching cells should look.")
            rule["booleanRule"] = {"condition": condition(op, value), "format": look}
        self._change(book, {"addConditionalFormatRule": {"rule": rule, "index": 0}})
        return ok({"ranges": listed(ranges)})

    def clear_conditional_formats(
        self, spreadsheet: str, sheet: Optional[str] = None
    ) -> Result:
        book = self._file_id(spreadsheet)
        rows = self._get(book, f"{_PROPERTIES},sheets.conditionalFormats").get("sheets")
        about = self._find_sheet(rows or [], sheet)
        rules = next(
            r.get("conditionalFormats") or []
            for r in rows or []
            if r["properties"]["sheetId"] == about["sheetId"]
        )
        if rules:
            self._change(
                book,
                *(
                    {
                        "deleteConditionalFormatRule": {
                            "sheetId": about["sheetId"],
                            "index": 0,
                        }
                    }
                    for _ in rules
                ),
            )
        return ok({"sheet": about["title"], "removed": len(rules)})

    def set_banding(
        self,
        spreadsheet: str,
        range: str,
        header_color: Optional[str] = None,
        colors: Optional[List[str]] = None,
        remove: bool = False,
    ) -> Result:
        """Alternating row colors."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        rows = self._get(book, f"{_PROPERTIES},sheets.bandedRanges").get("sheets") or []
        whole = self._whole(grid, sheet)
        old = [
            b["bandedRangeId"]
            for r in rows
            if r["properties"]["sheetId"] == grid["sheetId"]
            for b in r.get("bandedRanges") or []
            if b.get("bandedRangeId") is not None
            and _touch(whole, self._whole({**b["range"], "sheetId": 0}, sheet))
        ]
        requests = [{"deleteBanding": {"bandedRangeId": i}} for i in old]
        if not remove:
            pair = listed(colors) or ["white", "light gray"]
            if len(pair) != 2:
                raise ValueError("Give two colors.")
            requests.append(
                {
                    "addBanding": {
                        "bandedRange": {
                            "range": grid,
                            "rowProperties": clean(
                                {
                                    "headerColorStyle": _ink(header_color),
                                    "firstBandColorStyle": _ink(pair[0]),
                                    "secondBandColorStyle": _ink(pair[1]),
                                }
                            ),
                        }
                    }
                }
            )
        if requests:
            self._change(book, *requests)
        return ok({"range": unbox(grid, sheet["title"]), "banded": not remove})

    # ── rules, filters, tables ───────────────────────────────────────

    def set_validation(
        self,
        spreadsheet: str,
        range: str,
        kind: str,
        choices: Optional[List[str]] = None,
        choices_range: Optional[str] = None,
        op: Optional[str] = None,
        value: Any = None,
        reject: bool = True,
        help_text: Optional[str] = None,
        several: bool = False,
    ) -> Result:
        """Dropdowns, checkboxes and limits on what may be typed."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        rule: Optional[Dict[str, Any]] = None
        if kind == "dropdown":
            if choices_range:
                area = values_range(choices_range)
                test: Dict[str, Any] = {
                    "type": "ONE_OF_RANGE",
                    "values": [{"userEnteredValue": f"={area}"}],
                }
            elif listed(choices):
                test = {
                    "type": "ONE_OF_LIST",
                    "values": [{"userEnteredValue": str(c)} for c in listed(choices)],
                }
            else:
                raise ValueError("A dropdown needs choices or choices_range.")
            rule = {"condition": test, "showCustomUi": True}
            if several:
                test["allowMultipleSelections"] = True
                rule["customUiMode"] = "CHIP"
        elif kind == "checkbox":
            rule = {"condition": {"type": "BOOLEAN"}}
        elif kind in ("email", "url", "date"):
            names = {
                "email": "TEXT_IS_EMAIL",
                "url": "TEXT_IS_URL",
                "date": "DATE_IS_VALID",
            }
            rule = {"condition": {"type": names[kind]}}
        elif kind == "condition":
            rule = {"condition": condition(op, value)}
        elif kind != "none":
            raise ValueError(
                "kind is dropdown, checkbox, date, email, url, condition or none."
            )
        if rule is not None:
            rule["strict"] = bool(reject)
            if help_text:
                rule["inputMessage"] = help_text
        self._change(book, {"setDataValidation": clean({"range": grid, "rule": rule})})
        return ok({"range": unbox(grid, sheet["title"]), "rule": kind})

    def set_filter(
        self,
        spreadsheet: str,
        range: str,
        show: Optional[Dict[str, Any]] = None,
        hide: Optional[Dict[str, List[str]]] = None,
        view: Optional[str] = None,
        remove: bool = False,
    ) -> Result:
        """The filter of a sheet, or a named view of it."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        if remove:
            if not view:
                self._change(book, {"clearBasicFilter": {"sheetId": grid["sheetId"]}})
                return ok({"sheet": sheet["title"], "filter": "removed"})
            rows = self._get(book, "sheets.filterViews(filterViewId,title)")
            for row in rows.get("sheets") or []:
                for old in row.get("filterViews") or []:
                    if str(old.get("title")).lower() == view.lower():
                        ident = old["filterViewId"]
                        self._change(book, {"deleteFilterView": {"filterId": ident}})
                        return ok({"view": view, "filter": "removed"})
            raise ValueError(f"There is no filter view '{view}'.")
        specs: Dict[int, Dict[str, Any]] = {}
        for column, wanted in (show or {}).items():
            index = self._named_columns(book, grid, sheet, [column])[0][0]
            if not isinstance(wanted, dict):
                wanted = {"equals": wanted}
            if len(wanted) != 1:
                raise ValueError("One condition per column.")
            op, value = next(iter(wanted.items()))
            specs.setdefault(index, {})["condition"] = condition(op, value)
        for column, values in (hide or {}).items():
            index = self._named_columns(book, grid, sheet, [column])[0][0]
            specs.setdefault(index, {})["hiddenValues"] = [
                str(v) for v in listed(values)
            ]
        wanted_filter = clean(
            {
                "range": grid,
                "title": view,
                "filterSpecs": [
                    {"columnIndex": i, "filterCriteria": c}
                    for i, c in sorted(specs.items())
                ]
                or None,
            }
        )
        self._change(
            book,
            {"addFilterView" if view else "setBasicFilter": {"filter": wanted_filter}},
        )
        return ok(clean({"range": unbox(grid, sheet["title"]), "view": view}))

    def create_table(
        self,
        spreadsheet: str,
        range: str,
        name: str,
        types: Optional[Dict[str, Any]] = None,
    ) -> Result:
        """A real table (with typed columns) over cells that have a header."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        whole = self._whole(grid, sheet)
        columns = []
        for column, kind in (types or {}).items():
            index = self._named_columns(book, whole, sheet, [column])[0][0]
            choices = listed(kind) if isinstance(kind, (list, tuple)) else []
            word = "dropdown" if choices else str(kind)
            item: Dict[str, Any] = {
                "columnIndex": index - whole["startColumnIndex"],
                "columnName": column,
                "columnType": pick_word(word, _COLUMN_TYPES, "A column type"),
            }
            if word == "dropdown":
                if not choices:
                    raise ValueError(f"Give the choices of '{column}' as a list.")
                item["dataValidationRule"] = {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [{"userEnteredValue": str(c)} for c in choices],
                    }
                }
            columns.append(item)
        columns.sort(key=lambda c: c["columnIndex"])
        made = self._change(
            book,
            {
                "addTable": {
                    "table": clean(
                        {
                            "name": name,
                            "range": whole,
                            "columnProperties": columns or None,
                        }
                    )
                }
            },
        )[0]
        table = (made.get("addTable") or {}).get("table") or {}
        return ok(
            {
                "table": table.get("name", name),
                "table_id": table.get("tableId"),
                "range": unbox(whole, sheet["title"]),
            }
        )

    def delete_table(self, spreadsheet: str, name: str) -> Result:
        book = self._file_id(spreadsheet)
        rows = self._get(book, "sheets.tables(tableId,name)").get("sheets") or []
        tables = [t for r in rows for t in r.get("tables") or []]
        for table in tables:
            if name.lower() in (str(table.get("name")).lower(), table.get("tableId")):
                self._change(book, {"deleteTable": {"tableId": table["tableId"]}})
                return ok({"deleted": table.get("name")})
        names = ", ".join(str(t.get("name")) for t in tables) or "none"
        raise ValueError(f"There is no table '{name}'. Tables: {names}.")

    # ── pivot tables and charts ──────────────────────────────────────

    def create_pivot(
        self,
        spreadsheet: str,
        source: str,
        rows: List[str],
        values: List[Dict[str, Any]],
        columns: Optional[List[str]] = None,
        only: Optional[Dict[str, List[str]]] = None,
        to: Optional[str] = None,
    ) -> Result:
        """A live pivot table, on its own new sheet unless ``to`` says where."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, source)
        data = self._whole(grid, sheet)
        edge = data["startColumnIndex"]

        def groups(names: Any) -> List[Dict[str, Any]]:
            return [
                {
                    "sourceColumnOffset": index - edge,
                    "sortOrder": "ASCENDING",
                    "showTotals": True,
                }
                for index, _n in self._named_columns(book, data, sheet, names)
            ]

        worked = []
        for value in listed(values):
            if isinstance(value, str):
                value = {"column": value}
            index = self._named_columns(book, data, sheet, [value.get("column")])[0][0]
            function = value.get("function", "sum")
            worked.append(
                clean(
                    {
                        "sourceColumnOffset": index - edge,
                        "summarizeFunction": pick_word(
                            function, _FUNCTIONS, "function"
                        ),
                        "name": value.get("name"),
                    }
                )
            )
        if not worked:
            raise ValueError("Give at least one value to work out.")
        kept = [
            {
                "columnOffsetIndex": self._named_columns(book, data, sheet, [c])[0][0]
                - edge,
                "filterCriteria": {"visibleValues": [str(x) for x in listed(v)]},
            }
            for c, v in (only or {}).items()
        ]
        pivot = clean(
            {
                "source": data,
                "rows": groups(rows) or None,
                "columns": groups(columns) or None,
                "values": worked,
                "filterSpecs": kept or None,
            }
        )
        requests: List[Dict[str, Any]] = []
        if to:
            spot, about = self._place(book, to)
            start = {
                "sheetId": spot["sheetId"],
                "rowIndex": spot.get("startRowIndex", 0),
                "columnIndex": spot.get("startColumnIndex", 0),
            }
            title = about["title"]
        else:
            taken = self._get(book, "sheets.properties(sheetId,title)").get("sheets")
            ids = {s["properties"].get("sheetId", 0) for s in taken or []}
            titles = {s["properties"].get("title") for s in taken or []}
            title = f"Pivot of {sheet['title']}"[:90]
            number_ = 2
            while title in titles:
                title = f"Pivot of {sheet['title']}"[:85] + f" {number_}"
                number_ += 1
            new = next(i for i in _count(1) if i not in ids)
            requests.append(
                {"addSheet": {"properties": {"sheetId": new, "title": title}}}
            )
            start = {"sheetId": new, "rowIndex": 0, "columnIndex": 0}
        requests.append(
            {
                "updateCells": {
                    "rows": [{"values": [{"pivotTable": pivot}]}],
                    "start": start,
                    "fields": "pivotTable",
                }
            }
        )
        self._change(book, *requests)
        cell = f"{column_name(start['columnIndex'])}{start['rowIndex'] + 1}"
        return ok({"pivot": a1(title, cell)})

    def add_chart(
        self,
        spreadsheet: str,
        kind: str,
        data: str,
        title: Optional[str] = None,
        x_title: Optional[str] = None,
        y_title: Optional[str] = None,
        stacked: bool = False,
        legend: str = "bottom",
        colors: Optional[List[str]] = None,
        at: Optional[str] = None,
        width: int = 600,
        height: int = 371,
    ) -> Result:
        """The first column of ``data`` gives the labels, the others the values."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, data)
        area = self._whole(grid, sheet)
        first, last = area["startColumnIndex"], area["endColumnIndex"]
        head = self._first_row(book, area, sheet)
        has_header = not any(number(c) is not None for c in head[1:] or head)
        basic = kind in _CHARTS
        # Only these charts can be told about a header; the others start below it.
        if has_header and not basic:
            area = {**area, "startRowIndex": area["startRowIndex"] + 1}

        def source(index: int) -> Dict[str, Any]:
            column = {**area, "startColumnIndex": index, "endColumnIndex": index + 1}
            return {"sourceRange": {"sources": [column]}}

        place = pick_word(legend, _LEGENDS, "legend")
        spec: Dict[str, Any] = clean({"title": title})
        if kind == "number":
            spec["scorecardChart"] = {
                "keyValueData": source(last - 1),
                "aggregateType": "SUM",
                "numberFormatSource": "FROM_DATA",
            }
        elif last - first < 2:
            raise ValueError("The data needs a column of labels and one of values.")
        elif kind in ("pie", "donut"):
            spec["pieChart"] = {
                "domain": source(first),
                "series": source(first + 1),
                "legendPosition": place,
                **({"pieHole": 0.5} if kind == "donut" else {}),
            }
        elif kind == "histogram":
            spec["histogramChart"] = {
                "series": [
                    {"data": source(index)} for index in _steps(last, 1, first + 1)
                ],
                "legendPosition": place,
            }
        else:
            form = pick_word(
                kind,
                {**_CHARTS, "pie": "", "donut": "", "histogram": "", "number": ""},
                "kind",
            )
            side = "BOTTOM_AXIS" if kind == "bar" else "LEFT_AXIS"
            inks = [_ink(c) for c in listed(colors)]
            series = []
            for number_, index in enumerate(_steps(last, 1, first + 1)):
                item: Dict[str, Any] = {"series": source(index), "targetAxis": side}
                if form == "COMBO":
                    item["type"] = "COLUMN" if number_ == 0 else "LINE"
                if number_ < len(inks):
                    item["colorStyle"] = inks[number_]
                series.append(item)
            axes = [
                clean({"position": "BOTTOM_AXIS", "title": x_title}),
                clean({"position": "LEFT_AXIS", "title": y_title}),
            ]
            spec["basicChart"] = {
                "chartType": form,
                "legendPosition": place,
                "headerCount": int(has_header),
                "domains": [{"domain": source(first)}],
                "series": series,
                "axis": axes,
                **({"stackedType": "STACKED"} if stacked else {}),
            }
        if at:
            spot, about = self._place(book, at)
            anchor = {
                "sheetId": spot["sheetId"],
                "rowIndex": spot.get("startRowIndex", 0),
                "columnIndex": spot.get("startColumnIndex", 0),
            }
        else:  # next to the data
            about = sheet
            size = sheet.get("gridProperties") or {}
            anchor = {
                "sheetId": sheet["sheetId"],
                "rowIndex": grid.get("startRowIndex", 0),
                "columnIndex": min(last + 1, size.get("columnCount", 26) - 1),
            }
        made = self._change(
            book,
            {
                "addChart": {
                    "chart": {
                        "spec": spec,
                        "position": {
                            "overlayPosition": {
                                "anchorCell": anchor,
                                "widthPixels": int(width),
                                "heightPixels": int(height),
                            }
                        },
                    }
                }
            },
        )[0]
        chart = (made.get("addChart") or {}).get("chart") or {}
        return ok({"chart_id": chart.get("chartId"), "sheet": about["title"]})

    def delete_chart(self, spreadsheet: str, chart_id: int) -> Result:
        book = self._file_id(spreadsheet)
        self._change(book, {"deleteEmbeddedObject": {"objectId": int(chart_id)}})
        return ok({"deleted": chart_id})

    # ── names and protection ─────────────────────────────────────────

    def set_named_range(self, spreadsheet: str, name: str, range: str) -> Result:
        """Name a range, or point an existing name to another range."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        old = self._name_id(book, name)
        about = {"name": name, "range": grid}
        self._change(
            book,
            {
                "updateNamedRange": {
                    "namedRange": {**about, "namedRangeId": old},
                    "fields": "range",
                }
            }
            if old
            else {"addNamedRange": {"namedRange": about}},
        )
        return ok({"name": name, "range": unbox(grid, sheet["title"])})

    def _name_id(self, book: str, name: str) -> Optional[str]:
        rows = self._get(book, "namedRanges").get("namedRanges") or []
        return next(
            (r["namedRangeId"] for r in rows if r["name"].lower() == name.lower()),
            None,
        )

    def delete_named_range(self, spreadsheet: str, name: str) -> Result:
        book = self._file_id(spreadsheet)
        ident = self._name_id(book, name)
        if not ident:
            raise ValueError(f"There is no named range '{name}'.")
        self._change(book, {"deleteNamedRange": {"namedRangeId": ident}})
        return ok({"deleted": name})

    def protect_range(
        self,
        spreadsheet: str,
        range: str,
        editors: Optional[List[str]] = None,
        warning_only: bool = False,
        about: Optional[str] = None,
    ) -> Result:
        """Lock cells for everyone but the owner and the editors named."""
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, range)
        lock: Dict[str, Any] = {"range": grid, "warningOnly": bool(warning_only)}
        if about:
            lock["description"] = about
        if not warning_only:
            mine = str(self._load().email or "")
            people = [mine, *map(str, listed(editors))]
            lock["editors"] = {"users": [p for p in dict.fromkeys(people) if p]}
        made = self._change(book, {"addProtectedRange": {"protectedRange": lock}})[0]
        done = (made.get("addProtectedRange") or {}).get("protectedRange") or {}
        return ok(
            {
                "protection_id": done.get("protectedRangeId"),
                "range": unbox(grid, sheet["title"]),
            }
        )

    def unprotect_range(self, spreadsheet: str, protection_id: int) -> Result:
        book = self._file_id(spreadsheet)
        self._change(
            book, {"deleteProtectedRange": {"protectedRangeId": int(protection_id)}}
        )
        return ok({"unprotected": protection_id})

    # ── comments ─────────────────────────────────────────────────────

    def list_comments(self, spreadsheet: str, include_resolved: bool = False) -> Result:
        book = self._file_id(spreadsheet)
        about = self._get(
            book,
            f"{_PROPERTIES},sheets.commentAnchors,comments",
            commentsViewMode="COMMENTS_VIEW_MODE_INCLUDED",
        )
        cells = {
            a.get("anchorId"): unbox(a.get("range") or {}, r["properties"]["title"])
            for r in about.get("sheets") or []
            for a in r.get("commentAnchors") or []
        }

        def post(item: Dict[str, Any]) -> Dict[str, Any]:
            return compact(
                {
                    "by": (item.get("author") or {}).get("displayName"),
                    "text": item.get("content"),
                    "at": item.get("createTime"),
                    "assigned_to": item.get("assigneeEmail"),
                }
            )

        return ok(
            {
                "comments": [
                    compact(
                        {
                            "id": c.get("commentId"),
                            "cell": cells.get(c.get("anchorId")),
                            "resolved": c.get("status") == "RESOLVED" or None,
                            **post(c.get("headPost") or {}),
                            "replies": [
                                post(r)
                                for r in c.get("replies") or []
                                if not r.get("deleted")
                            ],
                        }
                    )
                    for c in about.get("comments") or []
                    if include_resolved or c.get("status") != "RESOLVED"
                ]
            }
        )

    def add_comment(
        self, spreadsheet: str, cell: str, text: str, assign_to: Optional[str] = None
    ) -> Result:
        book = self._file_id(spreadsheet)
        grid, sheet = self._place(book, cell)
        made = self._change(
            book,
            {
                "insertComment": clean(
                    {
                        "coordinate": {
                            "sheetId": grid["sheetId"],
                            "rowIndex": grid.get("startRowIndex", 0),
                            "columnIndex": grid.get("startColumnIndex", 0),
                        },
                        "content": text,
                        "assigneeEmailAddress": assign_to,
                    }
                )
            },
        )[0]
        thread = (made.get("insertComment") or {}).get("commentThread") or {}
        return ok(
            {"comment_id": thread.get("commentId"), "cell": unbox(grid, sheet["title"])}
        )

    def reply_comment(
        self,
        spreadsheet: str,
        comment_id: str,
        text: Optional[str] = None,
        resolve: Optional[bool] = None,
    ) -> Result:
        """Answer a comment, and close or reopen it."""
        if not text and resolve is None:
            raise ValueError("Give a text, or resolve.")
        book = self._file_id(spreadsheet)
        action = {True: "RESOLVE", False: "REOPEN", None: None}[resolve]
        self._change(
            book,
            {
                "addCommentReply": {
                    "commentId": comment_id,
                    "post": clean({"content": text, "commentAction": action}),
                }
            },
        )
        return ok(clean({"comment_id": comment_id, "resolved": resolve}))

    def delete_comment(self, spreadsheet: str, comment_id: str) -> Result:
        book = self._file_id(spreadsheet)
        self._change(book, {"deleteComment": {"commentId": comment_id}})
        return ok({"deleted": comment_id})


# ── small helpers ───────────────────────────────────────────────────────
# Several methods take ``range``, ``set``, ``color`` or ``borders`` as the name
# of an input, so these keep the originals within reach.

_steps = lambda stop, step, start=0: range(start, stop, step)  # noqa: E731
_sides = borders


def _bold_line(sheet_id: int) -> Dict[str, Any]:
    """The first row in bold."""
    look, fields = cell_format({"bold": True})
    return {
        "repeatCell": {
            "range": {"sheetId": sheet_id, "endRowIndex": 1},
            "cell": {"userEnteredFormat": look},
            "fields": f"userEnteredFormat({','.join(fields)})",
        }
    }


def _ink(value: Optional[str]) -> Optional[Dict[str, Any]]:
    return color(value) if value else None


def _count(start: int) -> Iterable[int]:
    while True:
        yield start
        start += 1


def _touch(one: Dict[str, Any], two: Dict[str, Any]) -> bool:
    return all(
        one[f"start{s}Index"] < two[f"end{s}Index"]
        and two[f"start{s}Index"] < one[f"end{s}Index"]
        for s in ("Row", "Column")
    )


def _work_out(name: str, index: Optional[int], rows: List[List[Any]]) -> Any:
    if index is None:
        return len(rows)
    cells = [r[index] for r in rows if index < len(r) and r[index] != ""]
    if name == "count":
        return len(cells)
    if name == "count_unique":
        return len({str(c).strip().lower() for c in cells})
    numbers = sorted(n for n in map(number, cells) if n is not None)
    if name == "count_numbers":
        return len(numbers)
    if not numbers:
        return 0 if name == "sum" else None
    middle = len(numbers) // 2
    value = {
        "sum": lambda: sum(numbers),
        "average": lambda: sum(numbers) / len(numbers),
        "min": lambda: numbers[0],
        "max": lambda: numbers[-1],
        "median": lambda: (
            numbers[middle]
            if len(numbers) % 2
            else (numbers[middle - 1] + numbers[middle]) / 2
        ),
    }[name]()
    value = round(value, 6)
    return int(value) if value == int(value) else value
