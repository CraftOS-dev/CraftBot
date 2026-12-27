"""CraftBot's side of browser sign-in for MCP servers: where the tokens are
kept and how the sign-in page opens (see agent_core.core.impl.mcp.oauth)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

# The user may have to create an account or find a password first.
_SIGN_IN_TIMEOUT_S = 300


class CredentialFiles:
    """One owner-only file per server in ``.credentials``. Its tokens are
    masked in logs like every credential there (app/security/redact.py)."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def _path(self, key: str) -> Path:
        return self._folder / f"mcp_{key}.json"

    def load(self, key: str) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def save(self, key: str, grant: Dict[str, Any]) -> None:
        from app.security.files import ensure_private_dir, write_private_json

        ensure_private_dir(self._folder)
        write_private_json(self._path(key), grant)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


async def _open_page(
    url: str, port: int, path: str
) -> Tuple[Optional[str], Optional[str]]:
    from craftos_integrations.oauth_flow import run_localhost_callback

    return await run_localhost_callback(
        url, port=port, timeout=_SIGN_IN_TIMEOUT_S, expected_path=path
    )


def enable() -> None:
    from agent_core.core.impl.mcp import oauth
    from app.config import PROJECT_ROOT

    oauth.configure(
        CredentialFiles(Path(PROJECT_ROOT) / ".credentials"), _open_page, "CraftBot"
    )
