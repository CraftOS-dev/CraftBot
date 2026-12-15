"""Obsidian provider: connect a vault on this computer.

**Auth decision.** There is nothing to authorize: Obsidian keeps a vault
as a folder of Markdown files on the user's own computer and has no cloud
API (Obsidian Sync and Publish are end-to-end services without one). The
connect field takes the vault: left empty it is the vault opened last in
Obsidian (from Obsidian's own vault list, ``obsidian.json``), or a vault
name, or the folder's path. ``auth_type`` is ``token`` because that is the
form with one text field; no secret is involved or stored.

**Identity.** One account = one vault, keyed by its folder path
(lowercased). The vault name is the default nickname. Connect more vaults
by adding more accounts.

**The app.** Everything works on the files, with Obsidian open or closed.
A few things only the running app can do (query a Base, run a command,
version history, Sync and Publish, bookmarks); those use the official
Obsidian CLI when the user has turned it on (Settings > General > Command
line interface, Obsidian 1.12.7+) and explain how to turn it on otherwise.

**Listening.** Watched folders and a hand-off tag, polled; see
``listener.py``.
"""

from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from .client import ObsidianClient, ObsidianConfig, find_vault
from .listener import ObsidianListener
from .operations import build_operations


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


class ObsidianProvider:
    id = "obsidian"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Obsidian"
    description = "Notes, tasks, daily notes, Canvas and Bases in your vault"
    icon = "obsidian"
    auth_type = "token"
    fields = [
        {
            "key": "vault",
            "label": "Vault",
            "placeholder": "(optional) leave empty for the vault you opened last",
        },
    ]
    connect_help = [
        "Leave Vault empty to connect the vault you opened last in Obsidian on "
        "this computer",
        "Or type a vault's name as Obsidian shows it, or the full path of the "
        "vault folder",
        "Each vault is its own account: connect again to add another vault",
        "Optional, for Bases queries, commands, version history, Sync and "
        "Publish: in Obsidian 1.12.7 or later, turn on Settings > General > "
        "Command line interface",
    ]
    supports_listening = True

    config_class = ObsidianConfig
    config_fields = [
        {
            "key": "watch_folders",
            "label": "Watch folders",
            "type": "list",
            "placeholder": "Inbox, Clippings",
            "help": (
                "Tell the agent about each new note in these folders, with its "
                "text. Edits to existing notes are not reported."
            ),
        },
        {
            "key": "watch_tag",
            "label": "Watch tag",
            "type": "text",
            "placeholder": "agent",
            "help": (
                "Tell the agent about each line where you add this tag, such as "
                "a task ending in #agent."
            ),
        },
    ]

    client_cls = ObsidianClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        path = _text(credential.get("vault_path"))
        if not path:
            return None
        return os.path.normpath(path).replace("\\", "/").rstrip("/").lower() or None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        name = _text(credential.get("vault_name"))
        if name:
            return name[:60]
        path = _text(credential.get("vault_path"))
        return os.path.basename(path.rstrip("\\/"))[:60] or None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError(
            "Obsidian vaults are local folders; there is no sign-in"
        )

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # nothing expires

    # ----- connect -----

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        entry = (
            credentials.get("vault")
            or credentials.get("vault_path")
            or credentials.get("path")
            or ""
        )
        vault, problem = find_vault(entry)
        if not vault:
            return False, problem, None
        credential = {
            "vault_path": vault["path"],
            "vault_name": vault["name"],
            "vault_id": vault["id"],
        }
        return (
            True,
            f"Obsidian vault connected: {vault['name']} ({vault['path']})",
            credential,
        )

    # ----- agent surface -----

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> ObsidianListener:
        return ObsidianListener(client, cursor, emit)
