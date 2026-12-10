"""Obsidian: one vault per account, read and written as files on disk.

Obsidian has no cloud API: a vault is a folder of Markdown files plus the
``.obsidian`` settings folder, and Obsidian's own agent connectors work on
those files directly (help.obsidian.md/connectors). So does this client,
which needs no plugin and works whether or not Obsidian is running:

- ``_core.py``      file access, resolving notes, inserting text, moving
                    with link updates, the trash
- ``_notes.py``     notes, search, links, properties, tags
- ``_planning.py``  tasks, daily and periodic notes, templates
- ``_files.py``     folders, attachments, Canvas, Bases, the vault, and the
                    app-only features through the official Obsidian CLI
- ``markdown.py``   Obsidian Flavored Markdown parsing and editing
- ``vault.py``      discovery, settings and link resolution
- ``app.py``        the Obsidian CLI and obsidian:// links
- ``moment.py``     Moment.js date formats (daily note names)

Every method returns ``{ok, result}`` or ``{error, details}``.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...logger import get_logger
from ._core import VaultCore
from ._files import FilesMixin
from ._notes import NotesMixin
from ._planning import PlanningMixin
from .vault import find_config_dir, registered_vaults

logger = get_logger(__name__)


@dataclass
class ObsidianCredential:
    # Absolute path of the vault folder.
    vault_path: str = ""
    # The vault's name (its folder name), as Obsidian shows it.
    vault_name: str = ""
    # Obsidian's id for the vault (obsidian.json), when it knows the vault.
    vault_id: str = ""


@dataclass
class ObsidianConfig:
    """Runtime knobs, read fresh from ``obsidian_config.json``."""

    # Folders whose new and changed notes are reported to the agent
    # (for example "Inbox" or "Clippings").
    watch_folders: List[str] = field(default_factory=list)
    # A tag (like "agent"): lines where the user adds it are reported.
    watch_tag: str = ""


OBSIDIAN = IntegrationSpec(
    name="obsidian",
    cred_class=ObsidianCredential,
    cred_file="obsidian.json",
    platform_id="obsidian",
)


# ════════════════════════════════════════════════════════════════════════
# Connecting a vault
# ════════════════════════════════════════════════════════════════════════


def find_vault(entry: str) -> Tuple[Optional[Dict[str, str]], str]:
    """(vault {path, name, id}, error). ``entry`` is empty (the vault
    opened last in Obsidian), a vault name or id, an obsidian:// link, or
    a folder path."""
    text = str(entry or "").strip().strip('"').strip("'")
    vaults = [v for v in registered_vaults() if v["exists"]]
    if text.lower().startswith("obsidian://"):
        query = parse_qs(urlparse(text).query)
        if query.get("path"):
            text = query["path"][0]
        elif query.get("vault"):
            text = query["vault"][0]
    if not text:
        if not vaults:
            return None, (
                "No Obsidian vaults found on this computer. Enter the full path "
                "of your vault folder."
            )
        v = vaults[0]
        return {"path": v["path"], "name": v["name"], "id": v["id"]}, ""
    by_id = [v for v in vaults if v["id"].lower() == text.lower()]
    by_name = [v for v in vaults if v["name"].lower() == text.lower()]
    if by_id or len(by_name) == 1:
        v = (by_id or by_name)[0]
        return {"path": v["path"], "name": v["name"], "id": v["id"]}, ""
    if len(by_name) > 1:
        paths = "; ".join(v["path"] for v in by_name)
        return (
            None,
            f"Several vaults are called {text}: {paths}. Enter the folder path instead.",
        )
    looks_like_path = bool(
        os.path.isabs(os.path.expanduser(text))
        or re.search(r"[\\/]", text)
        or text.startswith("~")
    )
    if not looks_like_path:
        known = ", ".join(v["name"] for v in vaults[:10])
        return None, (
            f"No vault called {text} on this computer."
            + (f" Vaults Obsidian knows: {known}." if known else "")
            + " You can also enter the vault folder's full path."
        )
    path = os.path.normpath(os.path.abspath(os.path.expanduser(text)))
    if not os.path.isdir(path):
        return None, f"No folder at {path}."
    if os.path.dirname(path) == path or os.path.normcase(path) == os.path.normcase(
        str(Path.home())
    ):
        return None, f"{path} is not a vault. Choose the vault folder itself."
    known = next(
        (v for v in vaults if os.path.normcase(v["path"]) == os.path.normcase(path)),
        None,
    )
    if known is None and not os.path.isdir(
        os.path.join(path, find_config_dir(Path(path)))
    ):
        return None, (
            f"{path} is not an Obsidian vault yet. Open it once in Obsidian "
            "(Open folder as vault), then connect it here."
        )
    return {
        "path": path,
        "name": os.path.basename(path),
        "id": known["id"] if known else "",
    }, ""


# ════════════════════════════════════════════════════════════════════════
# The client
# ════════════════════════════════════════════════════════════════════════


@register_client
class ObsidianClient(
    NotesMixin, PlanningMixin, FilesMixin, VaultCore, BasePlatformClient
):
    """One Obsidian vault (see ``provider.py``)."""

    spec = OBSIDIAN
    PLATFORM_ID = OBSIDIAN.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[ObsidianCredential] = None
        self._persist = None
        self._init_core()

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(ObsidianCredential.__dataclass_fields__)
        self._cred = ObsidianCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.vault_path)

    async def connect(self) -> None:
        if not self.has_credentials():
            raise RuntimeError("No Obsidian vault is connected.")
        if not self.root.is_dir():
            raise RuntimeError(f"The vault folder {self.root} no longer exists.")
        self._connected = True

    async def send_message(
        self, recipient: str, text: str, **kwargs: Any
    ) -> Dict[str, Any]:
        """Obsidian has no messages: "sending" adds the text to a note."""
        return await asyncio.to_thread(self.append_to_note, recipient, text)
