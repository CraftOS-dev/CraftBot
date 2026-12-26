"""Boxes, texts, colors and layouts in the words of the Slides API.

Everything here is pure. Places are percent of the slide, so ``left 50,
width 50`` is the right half of any slide. Texts may hold ``**bold**`` and
``[links](https://...)``; lists become bullets.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

EMU = 12_700  # per point


def listed(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def new_id(kind: str = "e") -> str:
    return f"{kind}_{uuid.uuid4().hex}"


def units(text: str) -> int:
    """Google counts text in UTF-16 units: an emoji is two."""
    return len(text.encode("utf-16-le")) // 2


# ── colors ──────────────────────────────────────────────────────────────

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
    "light gray": "F1F3F4",
    "light grey": "F1F3F4",
    "dark gray": "3C4043",
    "dark grey": "3C4043",
}
THEME = (
    "DARK1",
    "LIGHT1",
    "DARK2",
    "LIGHT2",
    "ACCENT1",
    "ACCENT2",
    "ACCENT3",
    "ACCENT4",
    "ACCENT5",
    "ACCENT6",
    "HYPERLINK",
    "FOLLOWED_HYPERLINK",
)


def rgb(value: Any) -> Dict[str, float]:
    text = str(value or "").strip().lower().replace("_", " ")
    code = _COLORS.get(text, text.lstrip("#"))
    if len(code) == 3:
        code = "".join(c * 2 for c in code)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", code):
        raise ValueError(
            f"'{value}' is not a color. Use #1a73e8, a simple name, or accent1 to "
            "accent6."
        )
    red, green, blue = (round(int(code[i : i + 2], 16) / 255, 4) for i in (0, 2, 4))
    return {"red": red, "green": green, "blue": blue}


def color(value: Any) -> Dict[str, Any]:
    """An OpaqueColor: a color of the theme, or a fixed one."""
    name = str(value or "").strip().upper()
    return {"themeColor": name} if name in THEME else {"rgbColor": rgb(value)}


def solid(value: Any, opacity: Optional[float] = None) -> Dict[str, Any]:
    fill: Dict[str, Any] = {"color": color(value)}
    if opacity is not None:
        if not 0 <= float(opacity) <= 100:
            raise ValueError("opacity is between 0 and 100.")
        fill["alpha"] = float(opacity) / 100
    return {"solidFill": fill}


# ── boxes ───────────────────────────────────────────────────────────────


def points(value: float) -> Dict[str, Any]:
    return {"magnitude": float(value), "unit": "PT"}


def emu(dimension: Any) -> float:
    if not isinstance(dimension, dict):
        return 0.0
    size = float(dimension.get("magnitude") or 0)
    return size * EMU if dimension.get("unit") == "PT" else size


def page_size(deck: Dict[str, Any]) -> Tuple[float, float]:
    size = deck.get("pageSize") or {}
    return emu(size.get("width")) or 9_144_000.0, emu(size.get("height")) or 5_143_500.0


def box_of(element: Dict[str, Any], page: Tuple[float, float]) -> Dict[str, float]:
    """Where an element is, in percent of the slide."""
    size, move = element.get("size") or {}, element.get("transform") or {}
    factor = EMU if move.get("unit") == "PT" else 1
    wide = emu(size.get("width")) * abs(float(move.get("scaleX") or 0))
    high = emu(size.get("height")) * abs(float(move.get("scaleY") or 0))
    return {
        "left": round(100 * float(move.get("translateX") or 0) * factor / page[0], 1),
        "top": round(100 * float(move.get("translateY") or 0) * factor / page[1], 1),
        "width": round(100 * wide / page[0], 1),
        "height": round(100 * high / page[1], 1),
    }


def checked(box: Dict[str, Any]) -> Dict[str, float]:
    out = {k: float(box[k]) for k in ("left", "top", "width", "height")}
    if out["width"] <= 0 or out["height"] < 0:
        raise ValueError("width and height must be above zero.")
    return out


def placed(
    slide: str, box: Dict[str, Any], page: Tuple[float, float]
) -> Dict[str, Any]:
    """PageElementProperties for a box in percent."""
    box = checked(box)
    return {
        "pageObjectId": slide,
        "size": {
            "width": {"magnitude": round(page[0] * box["width"] / 100), "unit": "EMU"},
            "height": {
                "magnitude": round(page[1] * box["height"] / 100),
                "unit": "EMU",
            },
        },
        "transform": {
            "scaleX": 1,
            "scaleY": 1,
            "translateX": round(page[0] * box["left"] / 100),
            "translateY": round(page[1] * box["top"] / 100),
            "unit": "EMU",
        },
    }


def moved(
    element: Dict[str, Any], box: Dict[str, Any], page: Tuple[float, float]
) -> Dict[str, Any]:
    """The transform that puts an existing element into a box. Its own size
    never changes; Google scales it."""
    box = checked(box)
    size = element.get("size") or {}
    wide, high = emu(size.get("width")), emu(size.get("height"))
    old = element.get("transform") or {}
    mirror_x = -1 if float(old.get("scaleX") or 1) < 0 else 1
    mirror_y = -1 if float(old.get("scaleY") or 1) < 0 else 1
    return {
        "scaleX": mirror_x * page[0] * box["width"] / 100 / wide if wide else 1,
        "scaleY": mirror_y * page[1] * box["height"] / 100 / high if high else 1,
        "translateX": page[0] * box["left"] / 100,
        "translateY": page[1] * box["top"] / 100,
        "unit": "EMU",
    }


# ── text ────────────────────────────────────────────────────────────────

_MARK = re.compile(r"\*\*(.+?)\*\*|\[([^\]]+)\]\((https?://[^)\s]+)\)", re.S)


def flatten(items: Iterable[Any], depth: int = 0) -> List[str]:
    """Nested lists as lines; a tab per level, as Google expects."""
    out: List[str] = []
    for item in items:
        if isinstance(item, (list, tuple)):
            out += flatten(item, depth + 1)
        else:
            text = re.sub(r"^\s*[-*•]\s+", "", str(item)).replace("\n", " ")
            out.append("\t" * depth + text)
    return out


def marked(text: str) -> Tuple[str, List[Tuple[int, int, Dict[str, Any]]]]:
    """Plain text, and the ranges that are bold or links."""
    plain, runs, last = "", [], 0
    for found in _MARK.finditer(text):
        plain += text[last : found.start()]
        shown = found[1] or found[2]
        start = units(plain)
        plain += shown
        style = {"bold": True} if found[1] else {"link": {"url": found[3]}}
        runs.append((start, units(plain), style))
        last = found.end()
    return plain + text[last:], runs


def text_requests(
    target: str,
    content: Any,
    *,
    cell: Optional[Tuple[int, int]] = None,
    replace: bool = False,
    numbered: bool = False,
) -> List[Dict[str, Any]]:
    """Put text into a shape or a table cell. A list becomes bullets."""
    where: Dict[str, Any] = {"objectId": target}
    if cell:
        where["cellLocation"] = {"rowIndex": cell[0], "columnIndex": cell[1]}
    out: List[Dict[str, Any]] = []
    if replace:
        out.append({"deleteText": {**where, "textRange": {"type": "ALL"}}})
    bullets = isinstance(content, (list, tuple))
    raw = "\n".join(flatten(content)) if bullets else str(content or "")
    text, runs = marked(raw)
    if not text:
        return out
    out.append({"insertText": {**where, "text": text, "insertionIndex": 0}})
    for start, end, style in runs:
        out.append(
            {
                "updateTextStyle": {
                    **where,
                    "textRange": {
                        "type": "FIXED_RANGE",
                        "startIndex": start,
                        "endIndex": end,
                    },
                    "style": style,
                    "fields": ",".join(style),
                }
            }
        )
    if bullets:  # last: Google removes the tabs, and the places above move
        out.append(
            {
                "createParagraphBullets": {
                    **where,
                    "textRange": {"type": "ALL"},
                    "bulletPreset": "NUMBERED_DIGIT_ALPHA_ROMAN"
                    if numbered
                    else "BULLET_DISC_CIRCLE_SQUARE",
                }
            }
        )
    return out


def read_text(content: Any) -> str:
    """The words of a TextContent; bullets keep their level."""
    lines: List[str] = []
    prefix = ""
    for part in (content or {}).get("textElements") or []:
        if "paragraphMarker" in part:
            bullet = part["paragraphMarker"].get("bullet")
            level = int((bullet or {}).get("nestingLevel") or 0)
            prefix = f"{'  ' * level}- " if bullet else ""
            lines.append("")
            continue
        words = (part.get("textRun") or part.get("autoText") or {}).get("content") or ""
        if not lines:
            lines.append("")
        if words and not lines[-1]:
            lines[-1] = prefix
        lines[-1] += words.rstrip("\n").replace("\x0b", "\n")
    return "\n".join(x for x in lines if x.strip(" -")).strip("\n")


def text_style(look: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A TextStyle and the fields it sets."""
    out: Dict[str, Any] = {}
    for name in ("bold", "italic", "underline", "strikethrough"):
        if look.get(name) is not None:
            out[name] = bool(look[name])
    if look.get("font"):
        out["fontFamily"] = look["font"]
    if look.get("font_size"):
        out["fontSize"] = points(look["font_size"])
    if look.get("color"):
        out["foregroundColor"] = {"opaqueColor": color(look["color"])}
    if look.get("highlight"):
        out["backgroundColor"] = {"opaqueColor": color(look["highlight"])}
    if look.get("link"):
        out["link"] = {"url": look["link"]}
    return out, list(out)


_ALIGN = {"left": "START", "center": "CENTER", "right": "END", "justify": "JUSTIFIED"}


def paragraph_style(look: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    out: Dict[str, Any] = {}
    if look.get("align"):
        if look["align"] not in _ALIGN:
            raise ValueError(f"align is one of: {', '.join(_ALIGN)}.")
        out["alignment"] = _ALIGN[look["align"]]
    if look.get("line_spacing"):
        out["lineSpacing"] = float(look["line_spacing"])
    return out, list(out)


# ── elements ────────────────────────────────────────────────────────────


def kind_of(element: Dict[str, Any]) -> str:
    for key, name in (
        ("table", "table"),
        ("image", "image"),
        ("video", "video"),
        ("line", "line"),
        ("sheetsChart", "chart"),
        ("elementGroup", "group"),
        ("wordArt", "word_art"),
        ("speakerSpotlight", "speaker_camera"),
    ):
        if key in element:
            return name
    shape = element.get("shape") or {}
    place = (shape.get("placeholder") or {}).get("type")
    if place in ("TITLE", "CENTERED_TITLE"):
        return "title"
    if place:
        return str(place).lower()
    return "text_box" if shape.get("shapeType") == "TEXT_BOX" else "shape"


def walk(elements: Any) -> Iterable[Dict[str, Any]]:
    """Every element, also those inside groups."""
    for element in elements or []:
        yield element
        yield from walk((element.get("elementGroup") or {}).get("children"))


def table_rows(table: Dict[str, Any]) -> List[List[str]]:
    return [
        [read_text(c.get("text")) for c in row.get("tableCells") or []]
        for row in table.get("tableRows") or []
    ]


def described(element: Dict[str, Any], page: Tuple[float, float]) -> Dict[str, Any]:
    """One element as the agent sees it."""
    kind = kind_of(element)
    shape = element.get("shape") or {}
    out: Dict[str, Any] = {
        "id": element.get("objectId"),
        "kind": kind,
        **box_of(element, page),
    }
    text = read_text(shape.get("text"))
    if text:
        out["text"] = text
    if kind == "shape":
        out["form"] = str(shape.get("shapeType") or "").lower()
    if kind == "table":
        out["cells"] = table_rows(element["table"])
    if kind == "image":
        source = element["image"].get("sourceUrl")
        if source:
            out["source"] = source
    if kind == "video":
        out["url"] = element["video"].get("url")
    if kind == "chart":
        out["spreadsheet_id"] = element["sheetsChart"].get("spreadsheetId")
        out["chart_id"] = element["sheetsChart"].get("chartId")
    if kind == "group":
        out["children"] = [
            described(c, page) for c in element["elementGroup"].get("children") or []
        ]
    about = element.get("description") or element.get("title")
    if about:
        out["alt_text"] = about
    return out


def title_of(slide: Dict[str, Any]) -> str:
    texts = []
    for element in walk(slide.get("pageElements")):
        text = read_text((element.get("shape") or {}).get("text"))
        if text and kind_of(element) == "title":
            return text.replace("\n", " ")
        if text:
            texts.append(text)
    return texts[0].split("\n")[0][:80] if texts else ""


def notes_of(slide: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """The id of the speaker notes, and what they say."""
    notes = (slide.get("slideProperties") or {}).get("notesPage") or {}
    ident = (notes.get("notesProperties") or {}).get("speakerNotesObjectId")
    for element in notes.get("pageElements") or []:
        if element.get("objectId") == ident:
            return ident, read_text((element.get("shape") or {}).get("text"))
    return ident, ""


# ── layouts and slide contents ──────────────────────────────────────────

LAYOUTS = {
    "blank": "BLANK",
    "title": "TITLE",
    "section": "SECTION_HEADER",
    "title_only": "TITLE_ONLY",
    "title_and_body": "TITLE_AND_BODY",
    "two_columns": "TITLE_AND_TWO_COLUMNS",
    "one_column": "ONE_COLUMN_TEXT",
    "main_point": "MAIN_POINT",
    "section_with_text": "SECTION_TITLE_AND_DESCRIPTION",
    "caption": "CAPTION_ONLY",
    "big_number": "BIG_NUMBER",
}
CONTENT = (
    "layout",
    "title",
    "subtitle",
    "body",
    "left",
    "right",
    "image",
    "table",
    "chart",
    "notes",
    "background",
    "numbered",
)
UNDER_TITLE = {"left": 4, "top": 22, "width": 92, "height": 70}


def guess_layout(content: Dict[str, Any]) -> str:
    """The layout a slide needs, from what it holds."""
    added = any(content.get(k) for k in ("image", "table", "chart"))
    if content.get("subtitle"):
        return "title"
    if content.get("right") or (content.get("left") and not content.get("body")):
        return "two_columns"
    if content.get("body"):
        return "two_columns" if added else "title_and_body"
    if content.get("title"):
        return "title_only" if added else "title"
    return "blank"


def places_of(layout: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """A layout's placeholders by what goes in: title, subtitle, bodies."""
    out: Dict[str, List[Dict[str, Any]]] = {"title": [], "subtitle": [], "body": []}
    for element in layout.get("pageElements") or []:
        about = (element.get("shape") or {}).get("placeholder") or {}
        kind = {
            "TITLE": "title",
            "CENTERED_TITLE": "title",
            "SUBTITLE": "subtitle",
            "BODY": "body",
        }.get(str(about.get("type")))
        if kind:
            out[kind].append(
                {"type": about["type"], "index": int(about.get("index") or 0)}
                | {"element": element}
            )
    out["body"].sort(key=lambda p: p["index"])
    return out
