"""Text and Markdown to ENML fragments, and ENML back to plain text.

Evernote note bodies are ENML: XHTML inside ``<en-note>``, well-formed XML,
no ``class`` or ``id`` attributes. ``edit_note`` takes ENML fragments, so
these helpers let the agent write ordinary text or light Markdown and read
notes back as text.

Markdown covered: headings, bullet and numbered lists, checkboxes
(``- [ ]`` / ``- [x]``), block quotes, horizontal rules, fenced code,
``**bold**``, ``*italic*``, ``inline code`` and ``[links](https://…)``.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import List, Optional, Tuple

_HEADING = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*#*\s*$")
_TODO = re.compile(r"^\s*[-*+]\s+\[( |x|X)\]\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_FENCE = re.compile(r"^\s*```")

_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_BOLD = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*|__(?!\s)(.+?)(?<!\s)__")
_ITALIC = re.compile(
    r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])"
    r"|(?<![\w_])_(?![\s_])(.+?)(?<![\s_])_(?![\w_])"
)


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _emphasis(escaped: str) -> str:
    escaped = _BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", escaped)
    return _ITALIC.sub(lambda m: f"<i>{m.group(1) or m.group(2)}</i>", escaped)


def _links_and_emphasis(segment: str) -> str:
    out: List[str] = []
    pos = 0
    for m in _LINK.finditer(segment):
        out.append(_emphasis(_escape(segment[pos : m.start()])))
        href = html.escape(m.group(2), quote=True)
        out.append(f'<a href="{href}">{_emphasis(_escape(m.group(1)))}</a>')
        pos = m.end()
    out.append(_emphasis(_escape(segment[pos:])))
    return "".join(out)


def _well_formed(fragment: str) -> bool:
    try:
        ET.fromstring(f"<x>{fragment}</x>")
        return True
    except ET.ParseError:
        return False


def inline_markdown(text: str) -> str:
    """One line of Markdown inline syntax as ENML; plain escaped text when
    the markup would not be well-formed (overlapping emphasis)."""
    out: List[str] = []
    pos = 0
    for m in _CODE.finditer(text):
        out.append(_links_and_emphasis(text[pos : m.start()]))
        out.append(f"<code>{_escape(m.group(1))}</code>")
        pos = m.end()
    out.append(_links_and_emphasis(text[pos:]))
    result = "".join(out)
    return result if _well_formed(result) else _escape(text)


def text_to_enml(text: str, markdown: bool = True) -> str:
    """An ENML fragment for ``text``: one ``<div>`` per line, blank lines
    kept, and (with ``markdown``) the Markdown listed in the module doc."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not markdown:
        return "".join(
            f"<div>{_escape(line)}</div>" if line.strip() else "<div><br/></div>"
            for line in lines
        )

    blocks: List[str] = []
    list_tag: Optional[str] = None
    items: List[str] = []
    code: Optional[List[str]] = None
    blank_pending = False

    def flush_list() -> None:
        nonlocal list_tag, items
        if list_tag and items:
            blocks.append(f"<{list_tag}>" + "".join(items) + f"</{list_tag}>")
        list_tag, items = None, []

    def add_block(block: str) -> None:
        nonlocal blank_pending
        if blank_pending and blocks:
            blocks.append("<div><br/></div>")
        blank_pending = False
        blocks.append(block)

    def add_item(tag: str, body: str) -> None:
        nonlocal list_tag, blank_pending
        if list_tag != tag:
            flush_list()
            if blank_pending and blocks:
                blocks.append("<div><br/></div>")
            blank_pending = False
            list_tag = tag
        items.append(f"<li>{inline_markdown(body)}</li>")

    for line in lines:
        if code is not None:
            if _FENCE.match(line):
                add_block("<pre>" + _escape("\n".join(code)) + "</pre>")
                code = None
            else:
                code.append(line)
            continue
        if _FENCE.match(line):
            flush_list()
            code = []
            continue
        if not line.strip():
            flush_list()
            blank_pending = True
            continue
        if _RULE.match(line):
            flush_list()
            add_block("<hr/>")
            continue
        m = _HEADING.match(line)
        if m:
            flush_list()
            level = len(m.group(1))
            add_block(f"<h{level}>{inline_markdown(m.group(2))}</h{level}>")
            continue
        m = _TODO.match(line)
        if m:
            flush_list()
            checked = "true" if m.group(1).lower() == "x" else "false"
            add_block(
                f'<div><en-todo checked="{checked}"/>{inline_markdown(m.group(2))}</div>'
            )
            continue
        m = _BULLET.match(line)
        if m:
            add_item("ul", m.group(1))
            continue
        m = _NUMBERED.match(line)
        if m:
            add_item("ol", m.group(1))
            continue
        m = _QUOTE.match(line)
        if m:
            flush_list()
            add_block(f"<blockquote>{inline_markdown(m.group(1))}</blockquote>")
            continue
        flush_list()
        add_block(f"<div>{inline_markdown(line)}</div>")

    if code is not None:  # unclosed fence: keep what was written
        add_block("<pre>" + _escape("\n".join(code)) + "</pre>")
    flush_list()
    return "".join(blocks)


# ── ENML to text ────────────────────────────────────────────────────────

_BLOCK_TAGS = {
    "div",
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "ul",
    "ol",
    "tr",
    "table",
    "blockquote",
    "pre",
    "en-note",
}


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self._links: List[Tuple[int, str]] = []

    def _newline(self) -> None:
        if self.out and not self.out[-1].endswith("\n"):
            self.out.append("\n")

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in _BLOCK_TAGS:
            self._newline()
        if tag == "br":
            self.out.append("\n")
        elif tag == "hr":
            self._newline()
            self.out.append("---\n")
        elif tag == "li":
            self.out.append("- ")
        elif tag == "td":
            self.out.append(
                " | " if self.out and not self.out[-1].endswith("\n") else ""
            )
        elif tag == "en-todo":
            self.out.append(
                "[x] " if a.get("checked", "").lower() == "true" else "[ ] "
            )
        elif tag == "en-media":
            label = " ".join(v for v in (a.get("type"), a.get("hash")) if v)
            self.out.append(f"[attachment {label}]")
        elif tag == "a":
            self._links.append((len(self.out), a.get("href", "")))

    def handle_endtag(self, tag):
        if tag == "a" and self._links:
            start, href = self._links.pop()
            shown = "".join(self.out[start:])
            if href and href not in shown:
                self.out.append(f" ({href})")
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_data(self, data):
        self.out.append(data)


def enml_to_text(enml: str) -> str:
    """Readable plain text from an ENML document or fragment: one line per
    block, ``- `` list items, ``[ ]``/``[x]`` checkboxes, link targets in
    brackets, and ``[attachment <type> <hash>]`` where files sit."""
    parser = _TextParser()
    parser.feed(enml or "")
    parser.close()
    text = "".join(parser.out)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()
