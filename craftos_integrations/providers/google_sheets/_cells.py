"""Cells, colors, formats and conditions in the words of the Sheets API.

Everything here is pure: text in A1 notation, or a condition the agent wrote,
in; the API's objects out.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

_CELL = re.compile(r"^\$?([A-Za-z]{1,3})?\$?([1-9]\d*)?$")


def listed(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


# ── A1 notation ─────────────────────────────────────────────────────────


def column_index(letters: str) -> int:
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - 64
    return number - 1


def column_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def split_range(text: Any) -> Tuple[Optional[str], str]:
    """``'My sheet'!A1:B2`` as (``My sheet``, ``A1:B2``)."""
    text = str(text or "").strip()
    if "!" not in text:
        return None, text
    sheet, _, cells = text.rpartition("!")
    sheet = sheet.strip()
    if len(sheet) > 1 and sheet[0] == sheet[-1] == "'":
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, cells.strip()


def is_cells(text: str) -> bool:
    """Whether text names cells (``A1``, ``A:C``, ``2:5``) and not a sheet."""
    parts = text.split(":")
    if not text or len(parts) > 2:
        return False
    found = [_CELL.match(p) for p in parts]
    if not all(found) or not all(p for p in parts):
        return False
    return len(parts) == 2 or all(found[0].groups())  # type: ignore[union-attr]


def quote_sheet(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def a1(sheet: Optional[str], cells: str = "") -> str:
    if not sheet:
        return cells
    return quote_sheet(sheet) + (f"!{cells}" if cells else "")


def values_range(text: Any) -> str:
    """A range as the values API reads it, with the sheet name quoted."""
    sheet, cells = split_range(text)
    if sheet is not None:
        return a1(sheet, cells)
    if is_cells(cells):
        return cells
    # A sheet or a named range; only a sheet name can need quotes.
    return cells if re.fullmatch(r"\w+", cells) else quote_sheet(cells)


def box(cells: str) -> Dict[str, int]:
    """``B2:D`` as zero-based, half-open edges; an open side is left out."""
    if not is_cells(cells):
        raise ValueError(f"'{cells}' is not a range. Write A1:C10, A:C or 2:5.")
    first, _, last = cells.partition(":")
    start = _CELL.match(first).groups()  # type: ignore[union-attr]
    end = _CELL.match(last or first).groups()  # type: ignore[union-attr]
    columns = [column_index(c) for c in (start[0], end[0]) if c]
    rows = [int(r) - 1 for r in (start[1], end[1]) if r]
    out: Dict[str, int] = {}
    if rows and start[1]:
        out["startRowIndex"] = min(rows) if len(rows) == 2 else rows[0]
    if end[1] and rows:
        out["endRowIndex"] = max(rows) + 1
    if columns and start[0]:
        out["startColumnIndex"] = min(columns) if len(columns) == 2 else columns[0]
    if end[0] and columns:
        out["endColumnIndex"] = max(columns) + 1
    return out


def unbox(grid: Dict[str, Any], sheet: Optional[str] = None) -> str:
    """A GridRange back in A1 notation."""
    row, end_row = grid.get("startRowIndex"), grid.get("endRowIndex")
    col, end_col = grid.get("startColumnIndex"), grid.get("endColumnIndex")
    if row is None and end_row is None and col is None and end_col is None:
        return a1(sheet) if sheet else ""
    if col is None and end_col is None:
        cells = f"{(row or 0) + 1}:{end_row or ''}"
    else:
        first = column_name(col or 0)
        last = column_name(end_col - 1) if end_col else ""
        start = "" if row is None and end_row is None else str((row or 0) + 1)
        cells = f"{first}{start}:{last}{end_row or ''}"
    begin, _, end = cells.partition(":")
    return a1(sheet, begin if begin == end and not begin.isalpha() else cells)


def line_range(grid: Dict[str, Any]) -> Dict[str, Any]:
    """Whole rows (``5:8``) or whole columns (``B:C``) as a DimensionRange."""
    edges = set(grid) - {"sheetId"}
    rows = edges == {"startRowIndex", "endRowIndex"}
    if not rows and edges != {"startColumnIndex", "endColumnIndex"}:
        raise ValueError("Name whole rows (5:8) or whole columns (B:C).")
    side = "Row" if rows else "Column"
    return {
        "sheetId": grid["sheetId"],
        "dimension": "ROWS" if rows else "COLUMNS",
        "startIndex": grid[f"start{side}Index"],
        "endIndex": grid[f"end{side}Index"],
    }


# ── values ──────────────────────────────────────────────────────────────

_KEEP_TEXT = re.compile(r"\+[\d\s().\-]{6,}|0\d+|\d{16,}")


def typed(value: Any, formulas: bool = True) -> Any:
    """A value as if typed into a cell. Phone numbers, leading zeros and long
    ids would turn into numbers, so an apostrophe keeps them text. Text from a
    file is never run as a formula (``formulas=False``)."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    text = str(value)
    runs = text[:1] in ("=", "+") and number(text) is None
    if _KEEP_TEXT.fullmatch(text) or (runs and not formulas):
        return f"'{text}"
    return text


def grid_of(rows: Any, as_typed: bool = True) -> List[List[Any]]:
    """Rows of cells; a flat list is one row."""
    rows = listed(rows)
    if not rows:
        raise ValueError("Give at least one row.")
    if any(isinstance(r, dict) for r in rows):
        raise ValueError("Each row is a list of cell values here.")
    if not isinstance(rows[0], (list, tuple)):
        rows = [rows]
    return [[typed(v) if as_typed else v for v in r] for r in rows]


def number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[\s,$€£¥]", "", str(value))
    try:
        return float(text[:-1]) / 100 if text.endswith("%") else float(text)
    except ValueError:
        return None


# ── conditions on records, checked here ─────────────────────────────────


def _same(cell: Any, value: Any) -> bool:
    left, right = number(cell), number(value)
    if left is not None and right is not None:
        return left == right
    return str(cell).strip().lower() == str(value).strip().lower()


def _order(cell: Any, value: Any, test: Callable[[Any, Any], bool]) -> bool:
    left, right = number(cell), number(value)
    if left is not None and right is not None:
        return test(left, right)
    if cell in ("", None):
        return False
    return test(str(cell).lower(), str(value).lower())  # ISO dates sort as text


TESTS: Dict[str, Callable[[Any, Any], bool]] = {
    "equals": _same,
    "not_equals": lambda c, v: not _same(c, v),
    "contains": lambda c, v: str(v).lower() in str(c).lower(),
    "not_contains": lambda c, v: str(v).lower() not in str(c).lower(),
    "starts_with": lambda c, v: str(c).lower().startswith(str(v).lower()),
    "in": lambda c, v: any(_same(c, x) for x in listed(v)),
    "empty": lambda c, v: (c in ("", None)) == bool(v),
    ">": lambda c, v: _order(c, v, lambda a, b: a > b),
    ">=": lambda c, v: _order(c, v, lambda a, b: a >= b),
    "<": lambda c, v: _order(c, v, lambda a, b: a < b),
    "<=": lambda c, v: _order(c, v, lambda a, b: a <= b),
}


def matcher(
    where: Optional[Dict[str, Any]], find: Callable[[str], int]
) -> Callable[[List[Any]], bool]:
    """``{"Status": "Open", "Amount": {">": 100}}`` as a test of one row."""
    tests = []
    for column, wanted in (where or {}).items():
        index = find(column)
        checks = wanted if isinstance(wanted, dict) else {"equals": wanted}
        for name, value in checks.items():
            if name not in TESTS:
                raise ValueError(f"Unknown op '{name}'. Use: {', '.join(TESTS)}.")
            tests.append((index, TESTS[name], value))

    def test(row: List[Any]) -> bool:
        return all(
            check(row[i] if i < len(row) else "", value) for i, check, value in tests
        )

    return test


# ── conditions the spreadsheet checks ───────────────────────────────────

_CONDITIONS = {
    ">": "NUMBER_GREATER",
    ">=": "NUMBER_GREATER_THAN_EQ",
    "<": "NUMBER_LESS",
    "<=": "NUMBER_LESS_THAN_EQ",
    "between": "NUMBER_BETWEEN",
    "not_between": "NUMBER_NOT_BETWEEN",
    "contains": "TEXT_CONTAINS",
    "not_contains": "TEXT_NOT_CONTAINS",
    "starts_with": "TEXT_STARTS_WITH",
    "ends_with": "TEXT_ENDS_WITH",
    "date_is": "DATE_EQ",
    "before": "DATE_BEFORE",
    "after": "DATE_AFTER",
    "empty": "BLANK",
    "not_empty": "NOT_BLANK",
    "formula": "CUSTOM_FORMULA",
}
_RELATIVE = {
    "past_year",
    "past_month",
    "past_week",
    "yesterday",
    "today",
    "tomorrow",
}


def condition(op: Any, value: Any = None) -> Dict[str, Any]:
    """A BooleanCondition."""
    name = str(op or "").strip().lower()
    values = listed(value)
    if name in ("equals", "=", "not_equals", "!="):
        numeric = values and number(values[0]) is not None
        kind = ("NUMBER" if numeric else "TEXT") + (
            "_EQ" if name in ("equals", "=") else "_NOT_EQ"
        )
    elif name in _CONDITIONS:
        kind = _CONDITIONS[name]
    else:
        raise ValueError(
            f"Unknown op '{op}'. Use: equals, not_equals, {', '.join(_CONDITIONS)}."
        )
    needed = (
        0 if kind in ("BLANK", "NOT_BLANK") else 2 if kind.endswith("BETWEEN") else 1
    )
    if len(values) != needed:
        raise ValueError(f"{name} needs {needed} value{'s' if needed != 1 else ''}.")
    if not needed:
        return {"type": kind}
    if kind in ("DATE_BEFORE", "DATE_AFTER", "DATE_EQ"):
        text = str(values[0]).strip().lower().replace(" ", "_")
        if text in _RELATIVE:
            return {"type": kind, "values": [{"relativeDate": text.upper()}]}
    if kind == "CUSTOM_FORMULA" and not str(values[0]).startswith("="):
        values = [f"={values[0]}"]
    return {"type": kind, "values": [{"userEnteredValue": str(v)} for v in values]}


# ── looks ───────────────────────────────────────────────────────────────

_COLORS = {
    "black": "000000",
    "white": "FFFFFF",
    "red": "EA4335",
    "orange": "FA903E",
    "yellow": "FBBC04",
    "green": "34A853",
    "blue": "4285F4",
    "purple": "A142F4",
    "gray": "9AA0A6",
    "grey": "9AA0A6",
    "light red": "F4C7C3",
    "light orange": "FCE8B2",
    "light yellow": "FFF2CC",
    "light green": "B7E1CD",
    "light blue": "D0E3FF",
    "light purple": "E3D1F9",
    "light gray": "F1F3F4",
    "light grey": "F1F3F4",
}


def color(value: Any) -> Dict[str, Any]:
    """``#1a73e8`` or a simple name as a ColorStyle."""
    text = str(value or "").strip().lower().replace("_", " ")
    code = _COLORS.get(text, text.lstrip("#"))
    if len(code) == 3:
        code = "".join(c * 2 for c in code)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", code):
        raise ValueError(f"'{value}' is not a color. Use #1a73e8 or a simple name.")
    red, green, blue = (int(code[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return {
        "rgbColor": {
            "red": round(red, 4),
            "green": round(green, 4),
            "blue": round(blue, 4),
        }
    }


_FORMATS = {
    "text": {"type": "TEXT"},
    "number": {"type": "NUMBER", "pattern": "#,##0.##"},
    "integer": {"type": "NUMBER", "pattern": "#,##0"},
    "percent": {"type": "PERCENT", "pattern": "0.0%"},
    "currency": {"type": "CURRENCY"},
    "date": {"type": "DATE", "pattern": "yyyy-mm-dd"},
    "time": {"type": "TIME", "pattern": "hh:mm"},
    "datetime": {"type": "DATE_TIME", "pattern": "yyyy-mm-dd hh:mm"},
}


def number_format(value: str) -> Dict[str, str]:
    """A name, a pattern such as ``$#,##0.00``, or a currency code."""
    text = str(value).strip()
    if text.lower() in _FORMATS:
        return dict(_FORMATS[text.lower()])
    if re.fullmatch(r"[A-Z]{3}", text):
        return {"type": "CURRENCY", "pattern": f'"{text}" #,##0.00'}
    bare = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", text).lower()
    day, hour = bool(re.search(r"[yd]|mmm", bare)), bool(re.search(r"[hs]", bare))
    if day or hour:
        kind = "DATE_TIME" if day and hour else "DATE" if day else "TIME"
    elif "%" in bare:
        kind = "PERCENT"
    elif re.search(r"[$€£¥₩₹]", text):
        kind = "CURRENCY"
    elif bare == "@":
        kind = "TEXT"
    else:
        kind = "NUMBER"
    return {"type": kind, "pattern": text}


_WRAP = {"wrap": "WRAP", "clip": "CLIP", "overflow": "OVERFLOW_CELL"}


def cell_format(style: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A CellFormat and the fields it sets, from the agent's words."""
    out: Dict[str, Any] = {}
    fields: List[str] = []
    text: Dict[str, Any] = {}
    for name, key in (
        ("bold", "bold"),
        ("italic", "italic"),
        ("underline", "underline"),
        ("strikethrough", "strikethrough"),
        ("font", "fontFamily"),
        ("font_size", "fontSize"),
    ):
        if style.get(name) is not None:
            text[key] = style[name]
    if style.get("color"):
        text["foregroundColorStyle"] = color(style["color"])
    if text:
        out["textFormat"] = text
        fields += [f"textFormat.{k}" for k in text]
    if style.get("background"):
        out["backgroundColorStyle"] = color(style["background"])
        fields.append("backgroundColorStyle")
    if style.get("number_format"):
        out["numberFormat"] = number_format(style["number_format"])
        fields.append("numberFormat")
    for name, key, allowed in (
        ("align", "horizontalAlignment", ("left", "center", "right")),
        ("vertical_align", "verticalAlignment", ("top", "middle", "bottom")),
    ):
        if style.get(name):
            if style[name] not in allowed:
                raise ValueError(f"{name} is one of: {', '.join(allowed)}.")
            out[key] = style[name].upper()
            fields.append(key)
    if style.get("wrap"):
        if style["wrap"] not in _WRAP:
            raise ValueError(f"wrap is one of: {', '.join(_WRAP)}.")
        out["wrapStrategy"] = _WRAP[style["wrap"]]
        fields.append("wrapStrategy")
    return out, fields


def borders(kind: str, line: str = "thin", ink: Optional[str] = None) -> Dict[str, Any]:
    """The sides of an UpdateBordersRequest."""
    styles = {
        "thin": "SOLID",
        "medium": "SOLID_MEDIUM",
        "thick": "SOLID_THICK",
        "dotted": "DOTTED",
        "dashed": "DASHED",
        "double": "DOUBLE",
    }
    outer = ("top", "bottom", "left", "right")
    sides = {
        "all": (*outer, "innerHorizontal", "innerVertical"),
        "none": (*outer, "innerHorizontal", "innerVertical"),
        "outer": outer,
        "inner": ("innerHorizontal", "innerVertical"),
        "top": ("top",),
        "bottom": ("bottom",),
        "left": ("left",),
        "right": ("right",),
    }
    if kind not in sides:
        raise ValueError(f"borders is one of: {', '.join(sides)}.")
    if line not in styles:
        raise ValueError(f"border_style is one of: {', '.join(styles)}.")
    side: Dict[str, Any] = {"style": "NONE" if kind == "none" else styles[line]}
    if kind != "none":
        side["colorStyle"] = color(ink or "black")
    return {name: side for name in sides[kind]}
