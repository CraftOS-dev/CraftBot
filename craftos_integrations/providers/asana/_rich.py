"""Markdown to the small set of HTML tags that Asana accepts.

Asana refuses a text with any other tag or with broken nesting, so everything
is escaped first and only known marks become tags. Asana has no paragraphs:
line breaks are line breaks.
"""

from __future__ import annotations

import html
import re
from typing import List

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\ufffe\uffff]")  # not allowed in XML
_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)\x00]+)\)")
_MARKS = (
    (re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*"), "strong"),
    (re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])"), "em"),
    (re.compile(r"(?<!\w)_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)"), "em"),
    (re.compile(r"~~(?=\S)(.+?)(?<=\S)~~"), "s"),
)
_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")


def _marks(text: str) -> str:
    """The first mark in the text, then what is in it and after it. Marks that
    cross each other therefore never make crossing tags."""
    found = [(m.start(), tag, m) for p, tag in _MARKS if (m := p.search(text))]
    if not found:
        return text
    start, tag, m = min(found, key=lambda f: f[0])
    return f"{text[:start]}<{tag}>{_marks(m[1])}</{tag}>{_marks(text[m.end() :])}"


def inline(text: str) -> str:
    """One line. Code and links are set aside, so marks in them stay."""
    kept: List[str] = []

    def keep(value: str) -> str:
        kept.append(value)
        return f"\x00{len(kept) - 1}\x00"

    def link(m: "re.Match[str]") -> str:
        address = html.escape(m[2], quote=True)
        return keep(f'<a href="{address}">{html.escape(m[1], quote=False)}</a>')

    text = _CODE.sub(
        lambda m: keep(f"<code>{html.escape(m[1], quote=False)}</code>"), text
    )
    text = _LINK.sub(link, text)
    text = _marks(html.escape(text, quote=False))
    while "\x00" in text:  # a link may hold code
        text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m[1])], text)
    return text


def _list(lines: List[str]) -> str:
    """A list, with one deeper level for indented items."""
    items = [_ITEM.match(line) for line in lines]
    out, stack = [], []
    for m in items:
        depth = 2 if stack and len(m[1]) >= 2 else 1
        tag = "ol" if m[2][0].isdigit() else "ul"
        while len(stack) > depth:
            out.append(f"</li></{stack.pop()}>")
        if len(stack) == depth and stack[-1] != tag:
            out.append(f"</li></{stack.pop()}>")
        if len(stack) == depth:
            out.append("</li>")
        while len(stack) < depth:
            out.append(f"<{tag}>")
            stack.append(tag)
        out.append(f"<li>{inline(m[3])}")
    while stack:
        out.append(f"</li></{stack.pop()}>")
    return "".join(out)


def to_html(text: str, lead: str = "", headings: bool = False) -> str:
    """The ``<body>`` for ``html_notes`` and ``html_text``. ``lead`` is ready
    HTML that goes first, such as mentions. Only tasks take ``headings`` and
    rules; elsewhere a heading is a bold line."""
    lines = _CONTROL.sub("", str(text).replace("\r\n", "\n")).split("\n")
    out: List[str] = []
    n = 0
    while n < len(lines):
        line = lines[n]
        if line.startswith("```"):
            end = n + 1
            while end < len(lines) and not lines[end].startswith("```"):
                end += 1
            code = html.escape("\n".join(lines[n + 1 : end]), quote=False)
            out.append(f"<pre>{code}</pre>")
            n = end + 1
            continue
        if _ITEM.match(line):
            end = n
            while end < len(lines) and _ITEM.match(lines[end]):
                end += 1
            out.append(_list(lines[n:end]))
            n = end
            continue
        head = _HEAD.match(line)
        if head and not headings:
            out.append(f"<strong>{inline(head[2])}</strong>\n")
        elif head:
            tag = "h1" if len(head[1]) == 1 else "h2"
            out.append(f"<{tag}>{inline(head[2])}</{tag}>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{inline(line[2:])}</blockquote>")
        elif re.fullmatch(r"\s*(-{3,}|\*{3,})\s*", line):
            out.append("<hr/>" if headings else "\n")
        else:
            out.append(inline(line) + "\n")
        n += 1
    return f"<body>{lead}{''.join(out).rstrip()}</body>"
