"""Evernote operations: built from Evernote's own tool definitions.

Evernote does not publish its tool parameters; they come from the live
server's ``tools/list`` after sign-in. This module is filled in from that
list once an account is connected.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation


def build_operations() -> List[Operation]:
    return []
