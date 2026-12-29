"""The apps Composio offers, from Composio's public catalog.

``apps.json`` ships with CraftBot, so the list is there at once and offline.
Once a day the running app reads Composio's public table
(docs.composio.dev/toolkits.md, about 200 KB) in the background and uses it
when it parses. The table is alphabetical and has no categories, so both the
order and the categories carry over from the shipped file by app id; an app
the shipped file does not know goes last. ``scripts/update_composio_catalog.py``
rebuilds the shipped file.

Order is Composio's own: the most used apps first.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ...logger import get_logger

logger = get_logger(__name__)

CATALOG_FILE = Path(__file__).with_name("apps.json")
TABLE_URL = "https://docs.composio.dev/toolkits.md"
LOGO_URL = "https://logos.composio.dev/api/{slug}"
REFRESH_SECONDS = 24 * 3600.0

SLUG = re.compile(r"^[a-z0-9_-]{1,80}$")
# | [Linear](/toolkits/linear.md) | `LINEAR` | 48 | 12 | OAUTH2, API_KEY | Yes |
_ROW = re.compile(
    r"^\|\s*\[(?P<name>.+?)\]\([^)]*\)\s*\|\s*`(?P<slug>[^`]+)`\s*\|\s*(?P<tools>\d+)\s*"
    r"\|\s*(?P<triggers>\d+)\s*\|\s*(?P<auth>[^|]*?)\s*\|\s*(?P<managed>[^|]*?)\s*\|\s*$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class App:
    slug: str
    name: str
    category: str = ""
    auth: Tuple[str, ...] = ()
    # Composio runs its own OAuth app for it, so signing in is one click.
    managed: bool = False
    tools: int = 0
    # Kinds of events a trigger can watch for.
    triggers: int = 0

    @property
    def needs_sign_in(self) -> bool:
        return self.auth != ("NO_AUTH",)

    @property
    def needs_own_app(self) -> bool:
        """OAuth is the only way in and Composio has no OAuth app for it, so
        the user first adds their own one in Composio."""
        return (
            bool(self.auth)
            and set(self.auth) <= {"OAUTH1", "OAUTH2"}
            and not self.managed
        )

    def as_row(self) -> List[Any]:
        return [
            self.slug,
            self.name,
            self.category,
            ",".join(self.auth),
            int(self.managed),
            self.tools,
            self.triggers,
        ]


def _from_row(row: List[Any]) -> App:
    slug, name, category, auth, managed, tools, triggers = row
    return App(
        slug,
        name,
        category,
        tuple(a for a in auth.split(",") if a),
        bool(managed),
        tools,
        triggers,
    )


def parse_table(text: str, categories: Dict[str, str]) -> List[App]:
    """The apps in Composio's Markdown table."""
    apps: Dict[str, App] = {}
    for m in _ROW.finditer(text or ""):
        slug = m["slug"].strip().lower()
        if not SLUG.match(slug) or slug in apps:
            continue
        auth = tuple(
            sorted(a.strip() for a in m["auth"].split(",") if a.strip().isidentifier())
        )
        apps[slug] = App(
            slug=slug,
            name=m["name"].replace("\\", "").strip(),
            category=categories.get(slug, ""),
            auth=auth,
            managed=m["managed"].lower() == "yes",
            tools=int(m["tools"]),
            triggers=int(m["triggers"]),
        )
    return list(apps.values())


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


class Catalog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._apps: List[App] = []
        self._by_slug: Dict[str, App] = {}
        self._checked_at = 0.0

    def _use(self, apps: List[App]) -> None:
        self._apps = apps
        self._by_slug = {app.slug: app for app in apps}

    def apps(self) -> List[App]:
        with self._lock:
            if not self._apps:
                data = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
                self._use([_from_row(row) for row in data["apps"]])
            due = time.monotonic() - self._checked_at > REFRESH_SECONDS
            if due or not self._checked_at:
                self._checked_at = time.monotonic() or 1.0
                threading.Thread(
                    target=self._refresh, name="composio-catalog", daemon=True
                ).start()
            return self._apps

    def _refresh(self) -> None:
        try:
            r = httpx.get(TABLE_URL, timeout=30.0, follow_redirects=True)
            r.raise_for_status()
            with self._lock:
                fresh = parse_table(
                    r.text, {app.slug: app.category for app in self._apps}
                )
                # A page that changed shape parses to little or nothing.
                if len(fresh) >= len(self._apps) // 2:
                    place = {app.slug: n for n, app in enumerate(self._apps)}
                    fresh.sort(key=lambda app: place.get(app.slug, len(place)))
                    self._use(fresh)
                else:
                    logger.warning(
                        f"[COMPOSIO] Catalog page had {len(fresh)} apps; kept the last list"
                    )
        except Exception as e:
            logger.info(f"[COMPOSIO] Catalog refresh skipped: {e}")

    def get(self, slug: str) -> Optional[App]:
        self.apps()
        return self._by_slug.get((slug or "").strip().lower())

    def find(self, text: str) -> Optional[App]:
        """The one app an id or a name ("Google Sheets") stands for."""
        app = self.get(text)
        if app is not None:
            return app
        wanted = _squash(text)
        if not wanted:
            return None
        return next(
            (a for a in self.apps() if wanted in (_squash(a.slug), _squash(a.name))),
            None,
        )

    def search(self, query: str, limit: int = 20) -> List[App]:
        """Best matches first; among equals, the most used apps first."""
        apps = self.apps()
        words = (query or "").lower().split()
        if not words:
            return apps[:limit]
        whole = _squash(query)

        def rank(app: App) -> Optional[int]:
            names = (_squash(app.name), _squash(app.slug))
            if whole in names:
                return 0
            if any(whole in n for n in names):
                return 1
            text = f"{app.name} {app.slug} {app.category}".lower()
            return 2 if all(w in text for w in words) else None

        ranked = [(r, n, a) for n, a in enumerate(apps) if (r := rank(a)) is not None]
        return [a for _, _, a in sorted(ranked, key=lambda x: x[:2])[:limit]]

    def similar(self, text: str, limit: int = 5) -> List[App]:
        """Search results, or the closest spellings when there are none."""
        found = self.search(text, limit)
        if found:
            return found
        close = get_close_matches((text or "").lower(), list(self._by_slug), limit, 0.7)
        return [self._by_slug[slug] for slug in close]


catalog = Catalog()
