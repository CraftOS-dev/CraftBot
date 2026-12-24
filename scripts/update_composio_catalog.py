"""Rebuild craftos_integrations/providers/composio/apps.json.

Reads Composio's public catalog (docs.composio.dev/data/toolkits.json, the
data behind its toolkits page) and keeps one short row per app:
[id, name, category, sign-in types, Composio-run OAuth app, tool count,
trigger count].

    python scripts/update_composio_catalog.py [path to a downloaded toolkits.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from craftos_integrations.providers.composio.catalog import (  # noqa: E402
    CATALOG_FILE,
    SLUG,
    App,
)

URL = "https://docs.composio.dev/data/toolkits.json"


def main() -> int:
    if len(sys.argv) > 1:
        data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    else:
        r = httpx.get(URL, timeout=120.0, follow_redirects=True)
        r.raise_for_status()
        data = r.json()
    apps = [
        App(
            slug=item["slug"].lower(),
            name=item["name"].strip(),
            category=item.get("category") or "",
            auth=tuple(sorted(item.get("authSchemes") or [])),
            managed=bool(item.get("composioManagedAuthSchemes")),
            tools=int(item.get("toolCount") or 0),
            triggers=int(item.get("triggerCount") or 0),
        )
        for item in data
        if SLUG.match(item["slug"].lower())
    ]
    if len(apps) < 1000:
        print(f"Only {len(apps)} apps parsed; the source changed. Nothing written.")
        return 1
    rows = ",\n".join(
        json.dumps(a.as_row(), ensure_ascii=False, separators=(",", ":")) for a in apps
    )
    CATALOG_FILE.write_text(
        '{"apps":[\n' + rows + "\n]}\n", encoding="utf-8", newline="\n"
    )
    print(f"Wrote {len(apps)} apps to {CATALOG_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
