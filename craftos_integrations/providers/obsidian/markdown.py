"""Obsidian Flavored Markdown: properties, links, tags, headings, tasks.

Pure functions over note text (``\\n`` line endings). Offsets returned by
the scanners index the original text, so callers can rewrite a link or a
tag in place.

- Properties are YAML frontmatter at the very top, between ``---`` lines.
  Values are read with YAML 1.2 rules (only ``true``/``false`` are
  booleans, ``007`` stays text), and edits are surgical: setting or
  removing a property rewrites that key's lines only, so the rest of the
  user's frontmatter (comments, quoting, order) is left exactly as it was.
- Links: ``[[Note]]``, ``[[Note#Heading|alias]]``, ``![[embed]]`` and
  Markdown ``[text](path.md)``. Code (fenced blocks and inline spans) is
  not scanned, as Obsidian does not treat links or tags there as real.
- Tags: ``#tag`` and ``#nested/tag`` after a space or at a line start,
  with at least one non-digit; plus the ``tags`` property.
- Tasks: ``- [ ]`` list items (also in quotes and callouts), with the
  Tasks plugin's emoji fields (📅 due, ⏳ scheduled, 🛫 start, ✅ done,
  ➕ created, ❌ cancelled, priorities, 🔁 recurrence) and Dataview's
  ``[due:: 2026-01-01]`` fields.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote

import yaml

# ════════════════════════════════════════════════════════════════════════
# Frontmatter
# ════════════════════════════════════════════════════════════════════════


def split_frontmatter(text: str) -> Tuple[Optional[str], str, int]:
    """(frontmatter YAML or None, body, line index where the body starts)."""
    if not text.startswith("---"):
        return None, text, 0
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        return None, text, 0
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1 :]), i + 1
    return None, text, 0


def compose(frontmatter: Optional[str], body: str) -> str:
    if frontmatter is None:
        return body
    fm = frontmatter.strip("\n")
    return f"---\n{fm}\n---\n{body}" if fm else f"---\n---\n{body}"


class _Loader(yaml.SafeLoader):
    """YAML 1.2 core scalars: no yes/no booleans, no octal or sexagesimal."""


_Loader.yaml_implicit_resolvers = {
    first: [
        r
        for r in resolvers
        if r[0]
        not in (
            "tag:yaml.org,2002:bool",
            "tag:yaml.org,2002:int",
            "tag:yaml.org,2002:float",
        )
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:int",
    re.compile(r"^(?:[-+]?(?:0|[1-9][0-9]*)|0x[0-9a-fA-F]+|0o[0-7]+)$"),
    list("-+0123456789"),
)
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(
        r"^(?:[-+]?(?:0|[1-9][0-9]*)?\.[0-9]+(?:[eE][-+]?[0-9]+)?"
        r"|[-+]?(?:0|[1-9][0-9]*)(?:\.[0-9]*)?[eE][-+]?[0-9]+"
        r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
    ),
    list("-+0123456789."),
)


def _construct_int(loader: yaml.SafeLoader, node: yaml.Node) -> int:
    value = loader.construct_scalar(node)
    if value.startswith("0x"):
        return int(value, 16)
    if value.startswith("0o"):
        return int(value[2:], 8)
    return int(value, 10)


_Loader.add_constructor("tag:yaml.org,2002:int", _construct_int)


def load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_Loader)


def jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    return value


def parse_properties(
    frontmatter: Optional[str],
) -> Tuple[Dict[str, Any], Optional[str]]:
    """(properties, error). A broken frontmatter yields ({}, reason)."""
    if frontmatter is None or not frontmatter.strip():
        return {}, None
    try:
        data = load_yaml(frontmatter)
    except yaml.YAMLError as exc:
        return {}, f"The properties block is not valid YAML: {exc}"
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return {}, "The properties block is not a list of name: value pairs."
    return jsonable(data), None


def note_properties(text: str) -> Tuple[Dict[str, Any], Optional[str]]:
    fm, _, _ = split_frontmatter(text)
    return parse_properties(fm)


_KEY_LINE = re.compile(
    r"""^(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)'|([^\s#'"\-][^\n]*?))[ \t]*:(?=[ \t]|$)"""
)


def _key_of(line: str) -> Optional[str]:
    m = _KEY_LINE.match(line)
    if not m:
        return None
    if m.group(1) is not None:
        try:
            return json.loads(f'"{m.group(1)}"')
        except ValueError:
            return m.group(1)
    if m.group(2) is not None:
        return m.group(2).replace("''", "'")
    return m.group(3).strip()


def property_blocks(frontmatter: str) -> List[List[Any]]:
    """[[key or None, [lines]], ...]: each top-level property with the
    lines that belong to it (list items, indented continuations)."""
    blocks: List[List[Any]] = []
    for line in frontmatter.split("\n") if frontmatter else []:
        key = _key_of(line)
        if key is not None:
            blocks.append([key, [line]])
        elif blocks and (line[:1] in (" ", "\t", "-") or not line.strip()):
            blocks[-1][1].append(line)
        else:
            blocks.append([None, [line]])
    return blocks


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")


def _plain_ok(text: str) -> bool:
    if not text or text != text.strip() or "\n" in text or "\t" in text:
        return False
    if _ISO_DATE.match(text):
        return True  # Obsidian keeps dates unquoted
    try:
        loaded = load_yaml(f"k: {text}")
    except yaml.YAMLError:
        return False
    return (
        isinstance(loaded, dict)
        and isinstance(loaded.get("k"), str)
        and loaded["k"] == text
    )


def yaml_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    if text == "":
        return '""'
    return text if _plain_ok(text) else json.dumps(text, ensure_ascii=False)


def _yaml_key(key: str) -> str:
    if re.match(r"^[^\s#'\"\-\[\]{},&*!|>%@`?:][^:#]*$", key) and key == key.strip():
        return key
    return json.dumps(key, ensure_ascii=False)


def property_lines(key: str, value: Any) -> List[str]:
    """Obsidian's own style: block lists, quoted links, unquoted dates."""
    head = _yaml_key(key)
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if not items:
            return [f"{head}: []"]
        out = [f"{head}:"]
        for item in items:
            if isinstance(item, (dict, list)):
                dumped = yaml.safe_dump(
                    [item],
                    sort_keys=False,
                    allow_unicode=True,
                    default_flow_style=False,
                ).rstrip("\n")
                out.extend(f"  {line}" for line in dumped.split("\n"))
            else:
                out.append(f"  - {yaml_scalar(item)}")
        return out
    if isinstance(value, dict):
        dumped = yaml.safe_dump(
            {key: value}, sort_keys=False, allow_unicode=True, default_flow_style=False
        ).rstrip("\n")
        return dumped.split("\n")
    scalar = yaml_scalar(value)
    return [f"{head}: {scalar}" if scalar else f"{head}:"]


def _find_block(blocks: List[List[Any]], key: str) -> Optional[int]:
    for i, (name, _) in enumerate(blocks):
        if name == key:
            return i
    lowered = key.lower()
    for i, (name, _) in enumerate(blocks):
        if isinstance(name, str) and name.lower() == lowered:
            return i
    return None


def edit_properties(
    text: str,
    updates: Optional[Dict[str, Any]] = None,
    remove: Iterable[str] = (),
    rename: Optional[Dict[str, str]] = None,
) -> str:
    """Set, remove or rename properties, touching only those keys' lines.
    Property names match exactly first, then ignoring case (Obsidian
    treats names case-insensitively)."""
    fm, body, _ = split_frontmatter(text)
    blocks = property_blocks(fm or "")
    for old, new in (rename or {}).items():
        idx = _find_block(blocks, old)
        if idx is None:
            continue
        lines = blocks[idx][1]
        first = lines[0]
        rest = first[_KEY_LINE.match(first).end() :]
        lines[0] = f"{_yaml_key(new)}:{rest}"
        blocks[idx][0] = new
    for key in remove:
        idx = _find_block(blocks, key)
        if idx is not None:
            del blocks[idx]
    for key, value in (updates or {}).items():
        idx = _find_block(blocks, key)
        lines = property_lines(blocks[idx][0] if idx is not None else key, value)
        if idx is None:
            # Keep trailing blank lines of the block above at the end.
            blocks.append([key, lines])
        else:
            blocks[idx][1] = lines
    out = [line for _, lines in blocks for line in lines]
    while out and not out[-1].strip():
        out.pop()
    if not any(line.strip() for line in out):
        return body if fm is not None else text
    return compose("\n".join(out), body if fm is not None else text)


# ════════════════════════════════════════════════════════════════════════
# Code masking
# ════════════════════════════════════════════════════════════════════════

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def mask_code(text: str) -> str:
    """The text with fenced code blocks and inline code blanked out
    (same length, newlines kept), so match offsets line up."""
    out: List[str] = []
    fence: Optional[str] = None
    for line in text.split("\n"):
        if fence is not None:
            out.append(" " * len(line))
            stripped = line.strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            continue
        m = _FENCE.match(line)
        if m:
            fence = m.group(1)
            out.append(" " * len(line))
            continue
        out.append(_INLINE_CODE.sub(lambda mm: " " * len(mm.group(0)), line))
    return "\n".join(out)


def mask_frontmatter(text: str) -> str:
    _, _, start = split_frontmatter(text)
    if not start:
        return text
    lines = text.split("\n")
    return "\n".join(
        (" " * len(line)) if i < start else line for i, line in enumerate(lines)
    )


def line_starts(text: str) -> List[int]:
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def line_of(starts: List[int], offset: int) -> int:
    """0-based line index containing ``offset``."""
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo


# ════════════════════════════════════════════════════════════════════════
# Links
# ════════════════════════════════════════════════════════════════════════

WIKILINK = re.compile(r"(!?)\[\[([^\[\]\n]+?)\]\]")
MDLINK = re.compile(
    r"(!?)\[((?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]\(\s*"
    r"(<[^<>\n]+>|(?:[^()\s]|\([^()\s]*\))+)"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'))?\s*\)"
)
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")


@dataclass
class Link:
    kind: str  # "wiki" or "markdown"
    embed: bool
    start: int  # offsets of the whole link in the text
    end: int
    linkpath: str  # target as written, decoded ("" = this note)
    subpath: str  # "#Heading" / "#^block" or ""
    display: str  # alias or link text
    line: int  # 0-based
    angle: bool = False  # markdown link written as <path>


@dataclass
class ExternalLink:
    url: str
    text: str
    line: int


def _wiki_parts(inner: str) -> Tuple[str, str, str]:
    target, _, alias = inner.partition("|")
    target = target.rstrip("\\")
    linkpath, hashsep, sub = target.partition("#")
    return linkpath.strip(), (f"#{sub}" if hashsep else ""), alias


def scan_links(text: str) -> Tuple[List[Link], List[ExternalLink]]:
    """Internal links (frontmatter included) and external URLs, skipping code."""
    masked = mask_code(text)
    starts = line_starts(text)
    links: List[Link] = []
    external: List[ExternalLink] = []
    for m in WIKILINK.finditer(masked):
        linkpath, sub, alias = _wiki_parts(m.group(2))
        links.append(
            Link(
                kind="wiki",
                embed=bool(m.group(1)),
                start=m.start(),
                end=m.end(),
                linkpath=linkpath,
                subpath=sub,
                display=alias,
                line=line_of(starts, m.start()),
            )
        )
    for m in MDLINK.finditer(masked):
        raw = m.group(3)
        angle = raw.startswith("<")
        url = raw[1:-1] if angle else raw
        line = line_of(starts, m.start())
        if _SCHEME.match(url):
            if url.lower().startswith(("http://", "https://")):
                external.append(ExternalLink(url=url, text=m.group(2), line=line))
            continue
        path, hashsep, sub = url.partition("#")
        links.append(
            Link(
                kind="markdown",
                embed=bool(m.group(1)),
                start=m.start(),
                end=m.end(),
                linkpath=unquote(path).strip(),
                subpath=f"#{unquote(sub)}" if hashsep else "",
                display=m.group(2),
                line=line,
                angle=angle,
            )
        )
    links.sort(key=lambda link: link.start)
    return links, external


def encode_md_path(path: str) -> str:
    """Obsidian's Markdown link encoding: spaces and a few specials."""
    return (
        path.replace("%", "%25")
        .replace(" ", "%20")
        .replace("(", "%28")
        .replace(")", "%29")
        .replace("#", "%23")
        .replace("^", "%5E")
    )


def render_link(link: Link, new_linkpath: str) -> str:
    """The link rewritten to a new target, keeping embed, heading and alias."""
    bang = "!" if link.embed else ""
    if link.kind == "wiki":
        alias = f"|{link.display}" if link.display else ""
        return f"{bang}[[{new_linkpath}{link.subpath}{alias}]]"
    target = new_linkpath + (link.subpath if link.subpath else "")
    url = (
        f"<{target}>"
        if link.angle
        else encode_md_path(new_linkpath)
        + ("#" + encode_md_path(link.subpath[1:]) if link.subpath else "")
    )
    return f"{bang}[{link.display}]({url})"


# ════════════════════════════════════════════════════════════════════════
# Tags
# ════════════════════════════════════════════════════════════════════════

TAG_CHARS = r"[^\s!\"#$%&'()*+,.:;<=>?@^`{|}~\[\]\\]+"
TAG = re.compile(r"(?:^|(?<=\s))#(" + TAG_CHARS + r")", re.M)


def valid_tag(tag: str) -> bool:
    return bool(re.search(r"[^\d/]", tag)) and not tag.startswith("/")


def normalize_tag(tag: Any) -> str:
    return str(tag or "").strip().lstrip("#").strip()


def property_tags(properties: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for key, value in properties.items():
        if str(key).lower() not in ("tags", "tag"):
            continue
        items = (
            value if isinstance(value, list) else re.split(r"[,\s]+", str(value or ""))
        )
        for item in items:
            tag = normalize_tag(item)
            if tag and tag not in out:
                out.append(tag)
    return out


@dataclass
class TagHit:
    tag: str
    start: int  # offset of "#"
    end: int
    line: int


def scan_inline_tags(text: str) -> List[TagHit]:
    masked = mask_frontmatter(mask_code(text))
    starts = line_starts(text)
    hits: List[TagHit] = []
    for m in TAG.finditer(masked):
        tag = m.group(1).rstrip("/")
        if valid_tag(tag):
            start = m.start(1) - 1
            hits.append(
                TagHit(
                    tag=tag,
                    start=start,
                    end=start + 1 + len(tag),
                    line=line_of(starts, start),
                )
            )
    return hits


def tag_matches(tag: str, wanted: str) -> bool:
    """``wanted`` matches itself and its nested tags, ignoring case."""
    tag, wanted = tag.lower(), normalize_tag(wanted).lower()
    return tag == wanted or tag.startswith(wanted + "/")


# ════════════════════════════════════════════════════════════════════════
# Headings and sections
# ════════════════════════════════════════════════════════════════════════

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")


@dataclass
class Heading:
    level: int
    text: str
    line: int


def scan_headings(text: str) -> List[Heading]:
    masked = mask_frontmatter(mask_code(text))
    out: List[Heading] = []
    for i, line in enumerate(masked.split("\n")):
        m = _HEADING.match(line)
        if m:
            out.append(Heading(level=len(m.group(1)), text=m.group(2).strip(), line=i))
    return out


def _clean_heading(text: str) -> str:
    return re.sub(r"^#+\s*", "", str(text or "")).strip().lower()


def find_section(text: str, heading: str) -> Optional[Tuple[Heading, int]]:
    """(heading, end line exclusive): the heading's lines up to the next
    heading of the same or a higher level."""
    wanted = _clean_heading(heading)
    headings = scan_headings(text)
    total = len(text.split("\n"))
    for i, h in enumerate(headings):
        if h.text.lower() == wanted:
            end = total
            for later in headings[i + 1 :]:
                if later.level <= h.level:
                    end = later.line
                    break
            return h, end
    return None


def block_ids(text: str) -> List[Tuple[str, int]]:
    masked = mask_code(text)
    out = []
    for i, line in enumerate(masked.split("\n")):
        m = re.search(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$", line)
        if m:
            out.append((m.group(1), i))
    return out


# ════════════════════════════════════════════════════════════════════════
# Tasks
# ════════════════════════════════════════════════════════════════════════

TASK = re.compile(r"^([ \t]*(?:>[ \t]*)*)([-*+]|\d+[.)])[ \t]+\[(.)\](?:[ \t]+(.*))?$")

_VS = "️?"
DATE_FIELDS = {
    "due": "(?:📅|📆|🗓)",
    "scheduled": "(?:⏳|⌛)",
    "start": "🛫",
    "done": "✅",
    "created": "➕",
    "cancelled": "❌",
}
EMOJI_OF = {
    "due": "📅",
    "scheduled": "⏳",
    "start": "🛫",
    "done": "✅",
    "created": "➕",
    "cancelled": "❌",
}
PRIORITY_EMOJI = {
    "highest": "🔺",
    "high": "⏫",
    "medium": "🔼",
    "low": "🔽",
    "lowest": "⏬",
}
_PRIORITY_OF = {v: k for k, v in PRIORITY_EMOJI.items()}
_PRIORITY_RE = re.compile("(?:" + "|".join(PRIORITY_EMOJI.values()) + ")" + _VS)
_RECUR_RE = re.compile(r"🔁" + _VS + r"\s*([^📅📆🗓⏳⌛🛫✅➕❌🔺⏫🔼🔽⏬^#\[]+)")
_DV_FIELD = re.compile(r"[\[(]([A-Za-z][\w -]*?)::\s*([^\])]*)[\])]")
_BLOCK_ID = re.compile(r"\s\^[A-Za-z0-9-]+\s*$")

STATUS_NAMES = {
    " ": "open",
    "x": "done",
    "X": "done",
    "-": "cancelled",
    "/": "in progress",
    ">": "deferred",
    "!": "important",
    "?": "question",
}


def _date_re(field: str) -> re.Pattern:
    return re.compile(DATE_FIELDS[field] + _VS + r"\s*(\d{4}-\d{2}-\d{2})")


def parse_task_text(text: str) -> Dict[str, Any]:
    """Fields of a task line's text (after the checkbox)."""
    fields: Dict[str, Any] = {}
    for name in DATE_FIELDS:
        m = _date_re(name).search(text)
        if m:
            fields[name] = m.group(1)
    m = _PRIORITY_RE.search(text)
    if m:
        fields["priority"] = _PRIORITY_OF.get(m.group(0).replace("️", ""), "")
    m = _RECUR_RE.search(text)
    if m:
        fields["recurrence"] = m.group(1).strip()
    for m in _DV_FIELD.finditer(text):
        key = m.group(1).strip().lower()
        if (
            key in ("due", "scheduled", "start", "completion", "created")
            and key not in fields
        ):
            fields["done" if key == "completion" else key] = m.group(2).strip()
        elif key == "priority" and "priority" not in fields:
            fields["priority"] = m.group(2).strip().lower()
    description = text
    for name in DATE_FIELDS:
        description = _date_re(name).sub("", description)
    description = _PRIORITY_RE.sub("", description)
    description = re.sub(
        r"🔁" + _VS + r"\s*[^📅📆🗓⏳⌛🛫✅➕❌🔺⏫🔼🔽⏬^#\[]+", "", description
    )
    description = _BLOCK_ID.sub("", description)
    fields["description"] = re.sub(r"\s{2,}", " ", description).strip()
    return fields


@dataclass
class Task:
    line: int  # 0-based
    prefix: str  # indentation / quote markers
    marker: str  # "-", "*", "+", "1."
    status: str  # the checkbox character
    text: str  # everything after the checkbox

    @property
    def done(self) -> bool:
        return self.status in ("x", "X")

    def render(self) -> str:
        return f"{self.prefix}{self.marker} [{self.status}]" + (
            f" {self.text}" if self.text else ""
        )


def parse_task(line_text: str, line: int = 0) -> Optional[Task]:
    m = TASK.match(line_text)
    if not m:
        return None
    return Task(
        line=line,
        prefix=m.group(1),
        marker=m.group(2),
        status=m.group(3),
        text=(m.group(4) or "").rstrip(),
    )


def scan_tasks(text: str) -> List[Task]:
    masked = mask_frontmatter(mask_code(text)).split("\n")
    lines = text.split("\n")
    out: List[Task] = []
    for i, masked_line in enumerate(masked):
        if "[" not in masked_line:
            continue
        if TASK.match(masked_line):
            task = parse_task(lines[i], i)
            if task:
                out.append(task)
    return out


def _strip_field(text: str, field: str) -> str:
    text = _date_re(field).sub("", text)
    dv = "completion" if field == "done" else field
    text = re.sub(r"[\[(]" + dv + r"::[^\])]*[\])]", "", text, flags=re.I)
    return re.sub(r"[ \t]{2,}", " ", text).rstrip()


def _insert_before_block_id(text: str, addition: str) -> str:
    m = _BLOCK_ID.search(text)
    if m:
        return f"{text[: m.start()].rstrip()} {addition}{text[m.start() :]}"
    return f"{text.rstrip()} {addition}".strip()


def set_task_field(
    text: str, field: str, value: Optional[str], dataview: bool = False
) -> str:
    """Set (or with None, remove) a date field, keeping the user's style."""
    had_dataview = bool(
        re.search(
            r"[\[(]" + ("completion" if field == "done" else field) + r"::", text, re.I
        )
    )
    text = _strip_field(text, field)
    if not value:
        return text
    if had_dataview or dataview:
        key = "completion" if field == "done" else field
        return _insert_before_block_id(text, f"[{key}:: {value}]")
    return _insert_before_block_id(text, f"{EMOJI_OF[field]} {value}")


def set_task_priority(text: str, priority: Optional[str]) -> str:
    text = re.sub(r"[ \t]{2,}", " ", _PRIORITY_RE.sub("", text)).rstrip()
    emoji = PRIORITY_EMOJI.get(str(priority or "").lower())
    if not emoji:
        return text
    # Tasks puts priority right after the description, before dates.
    m = re.search(r"\s(?:📅|📆|🗓|⏳|⌛|🛫|✅|➕|❌|🔁)", text)
    if m:
        return f"{text[: m.start()]} {emoji}{text[m.start() :]}"
    return _insert_before_block_id(text, emoji)


def set_task_description(text: str, description: str) -> str:
    """Replace the description, keeping fields and the block id."""
    tail_start = len(text)
    m = re.search(
        r"\s(?:"
        + "|".join(PRIORITY_EMOJI.values())
        + r"|📅|📆|🗓|⏳|⌛|🛫|✅|➕|❌|🔁|\[\w[\w -]*::|\(\w[\w -]*::)",
        text,
    )
    if m:
        tail_start = m.start()
    b = _BLOCK_ID.search(text)
    if b and b.start() < tail_start:
        tail_start = b.start()
    return f"{description.strip()}{text[tail_start:]}"
