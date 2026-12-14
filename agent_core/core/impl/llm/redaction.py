# -*- coding: utf-8 -*-
"""Superseded observations: collapse an old block of text to its stub.

An action result may carry an *observation*: a block of text that describes
the world as it was right after the action, such as a browser page view. Once a
newer observation of the same kind exists, the old one only costs tokens. Its
element numbers are stale, and the page it describes is gone. The event stream
replaces it with a short stub (``EventStream``), and the session history the
model is sent is changed to match (``LLMInterface.redact_session_history``).

A block is delimited by an opening tag carrying its ``ref`` and a closing tag
repeating it::

    <page ref="p7:3f9a1c">
    ...
    </page ref="p7:3f9a1c">

The ref ends in a random nonce. Text inside the block, which may come from
an untrusted web page, cannot close the block early or forge one, because it
cannot know the nonce.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Mapping, Tuple

_TAG = r"[A-Za-z_][\w-]*"


def _block(ref: str) -> "re.Pattern[str]":
    quoted = re.escape(ref)
    return re.compile(
        rf"<(?P<tag>{_TAG}) ref=\"{quoted}\"(?:[^>]*[^/>])?>.*?</(?P=tag) ref=\"{quoted}\">",
        re.S,
    )


def redact_text(text: str, stubs: Mapping[str, str]) -> str:
    """``text`` with every block whose ref is in ``stubs`` replaced by its stub."""
    if not text or not stubs:
        return text
    for ref, stub in stubs.items():
        if ref and ref in text:
            text = _block(ref).sub(lambda _m, s=stub: s, text)
    return text


def _text_slots(message: Dict[str, Any]) -> Iterator[Tuple[Any, Any]]:
    """Every (container, key) of ``message`` holding text, whatever the
    provider's message shape:

    - Anthropic and OpenAI: ``content`` is a string or a list of text blocks;
    - Bedrock: ``content`` is a list of ``{"text": ...}``;
    - Gemini: ``parts`` is a list of ``{"text": ...}``.
    """
    for field in ("content", "parts"):
        value = message.get(field)
        if isinstance(value, str):
            yield message, field
        elif isinstance(value, list):
            for block in value:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    yield block, "text"


def redact_messages(
    messages: List[Dict[str, Any]], stubs: Mapping[str, str]
) -> List[Tuple[str, str]]:
    """Collapse superseded blocks in the user messages of ``messages``, in
    place. Returns the (old, new) text of every slot that changed."""
    changed: List[Tuple[str, str]] = []
    if not stubs:
        return changed
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        for container, key in _text_slots(message):
            old = container[key]
            new = redact_text(old, stubs)
            if new != old:
                container[key] = new
                changed.append((old, new))
    return changed
