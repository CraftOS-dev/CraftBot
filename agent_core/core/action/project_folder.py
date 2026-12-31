# -*- coding: utf-8 -*-
"""The one rule that makes a chat's tools work in its project folder.

Actions declare which of their inputs are local paths (``file_params``,
``path_params``) and which one is the folder they work in (``folder_param``).
In a chat with a project folder:

- a relative path starts from the project folder;
- a call that gives no folder to work in works in the project folder.

ActionManager.execute_action applies it before the security gate, so every
check and every action reads the real path. Pure path arithmetic: nothing
here touches the disk.
"""

from __future__ import annotations

import ntpath
import os
from typing import Any, Dict


def in_folder(path: Any, folder: str) -> Any:
    """``path``, started from ``folder`` when it is relative. An address
    ("https://...", "data:...") and anything that is not text stay as they
    are."""
    if not isinstance(path, str):
        return path
    text = path.strip()
    if not text or text.startswith("~") or "://" in text or text.startswith("data:"):
        return path
    # "/x" and "C:x" are not relative to a folder on Windows either.
    if os.path.isabs(text) or text[0] in "/\\" or ntpath.splitdrive(text)[0]:
        return path
    return os.path.normpath(os.path.join(folder, text))


def _resolve(value: Any, folder: str, separator: Any) -> Any:
    if isinstance(value, str):
        if separator and separator in value:
            return separator.join(
                str(in_folder(part, folder)) for part in value.split(separator)
            )
        return in_folder(value, folder)
    if isinstance(value, list):
        return [in_folder(item, folder) for item in value]
    if isinstance(value, dict):
        return {name: in_folder(item, folder) for name, item in value.items()}
    return value


def inputs_in_project(
    action: Any, input_data: Dict[str, Any], folder: str
) -> Dict[str, Any]:
    """The inputs ``action`` runs with in a chat that works in ``folder``:
    ``input_data`` itself when nothing changes, else a copy."""
    changed: Dict[str, Any] = {}
    separator = getattr(action, "path_separator", None)
    for param in (
        *(getattr(action, "file_params", None) or ()),
        *(getattr(action, "path_params", None) or ()),
    ):
        value = input_data.get(param)
        resolved = _resolve(value, folder, separator)
        if resolved != value:
            changed[param] = resolved
    param = getattr(action, "folder_param", None)
    if param and not str(input_data.get(param) or "").strip():
        changed[param] = folder
    return {**input_data, **changed} if changed else input_data


__all__ = ["in_folder", "inputs_in_project"]
