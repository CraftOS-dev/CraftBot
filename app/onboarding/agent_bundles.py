# -*- coding: utf-8 -*-
"""Agent bundles offered by the setup wizard's optional steps.

"Personalize" on the agent-name step asks two questions: what the user wants
help with (a goal) and what matters most within it (a priority). The answers
recommend an agent bundle from CraftOS-dev/craftbot-agent-bundles: a
``.craftbot`` profile with a persona, skills and MCP servers for one role.
The role step after them lists every bundle with the recommended one
preselected; the user may pick another, or the General Assistant (no
bundle). Launching downloads the picked bundle and imports it with the
profile importer in "add" mode: it adds what the agent lacks and never
replaces what CraftBot ships.

The question tree and the bundle pins live in ``agent_bundles.json`` next to
this file, generated from craftbot-live's catalog so both ask the same
questions. Bundles are listed by domain, with the name from each bundle's
manifest and the summary from the bundle repository's README at the pinned
commit. Each bundle is pinned to that commit with its sha256, so a changed
or tampered file is refused before anything is imported.

Ids are stable: the browser uses them as label keys, and craftbot-live
stores them. Add ids freely; never rename or reuse one.
"""

from __future__ import annotations

import json
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.logger import logger

CATALOG_PATH = Path(__file__).with_name("agent_bundles.json")

# The questions' "Something else" option: it recommends no bundle.
OTHER = "other"

# The role step's General Assistant option: no bundle, the agent keeps
# CraftBot's default setup.
DEFAULT_ROLE = "default"

# The whole download gets 45 seconds, as in hosted setup; after that the
# wizard launches the agent with its default setup. A read that stalls for
# 20 seconds ends an attempt early.
DOWNLOAD_DEADLINE_SECONDS = 45
DOWNLOAD_STALL_SECONDS = 20


@lru_cache(maxsize=1)
def catalog() -> Dict[str, Any]:
    """The question tree and bundle pins, read once."""
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def goals() -> List[Dict[str, Any]]:
    """Goals in the order they are shown, each with its priorities."""
    return catalog()["goals"]


def bundles() -> Dict[str, Dict[str, Any]]:
    """Every pinned bundle by slug, in the order the role step lists them."""
    return catalog()["bundles"]


def find_goal(goal_id: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(goal_id, str):
        return None
    return next((g for g in goals() if g["id"] == goal_id), None)


def needs_priority(goal: Optional[Dict[str, Any]]) -> bool:
    """A goal with a single priority implies it, so the question is skipped."""
    return bool(goal) and len(goal["priorities"]) > 1


def effective_priority(goal_id: Any, priority_id: Any) -> Optional[Dict[str, Any]]:
    """The chosen priority, or the goal's only one; None while undecided."""
    goal = find_goal(goal_id)
    if not goal:
        return None
    if not needs_priority(goal):
        return goal["priorities"][0]
    return next((p for p in goal["priorities"] if p["id"] == priority_id), None)


def bundle_for(goal_id: Any, priority_id: Any) -> Optional[str]:
    """Slug of the bundle the answers recommend, or None for the default agent."""
    priority = effective_priority(goal_id, priority_id)
    return priority["bundle"] if priority else None


def bundle_url(slug: str) -> Optional[str]:
    """Download URL of a pinned bundle, or None for a slug with no pin.

    Only https sources are used: the checksum proves the content, and https
    keeps the request itself private.
    """
    if slug not in bundles():
        return None
    source = catalog()["source"]
    template = source["url_template"]
    if not template.startswith("https://") or "{slug}" not in template:
        logger.error("[ONBOARDING] Bundle URL template must be https with {slug}")
        return None
    return template.replace("{ref}", source["ref"]).replace("{slug}", slug)


def install_bundle(slug: str) -> Dict[str, Any]:
    """Download a pinned bundle, verify it, and import it in add mode.

    Add mode applies the bundle's SOUL.md (its persona) and ROLE.md (its
    role reference), adds the skills the agent lacks, and adds the MCP servers it lacks
    switched off. Skills and servers the agent already has keep CraftBot's
    own copy: bundles carry copies of CraftBot's skills from the CraftBot
    they were built with, which may be older. AGENT.md, CraftBot's
    operations manual, is never touched. Nothing is removed.
    Blocking (network and file IO): call it off the event loop.

    Returns the importer's result (``success``, ``summary``,
    ``framework_packages``...) with ``slug`` added; on failure ``success`` is
    False and ``error`` says why. Never raises.
    """
    url = bundle_url(slug)
    if url is None:
        return {"success": False, "slug": slug, "error": f"No pinned bundle for {slug}"}
    pin = bundles()[slug]

    from app.downloads import download
    from app.ui_layer.settings.profile_bundle import import_profile

    try:
        with tempfile.TemporaryDirectory(prefix="craftbot_bundle_") as tmp:
            path = download(
                url,
                str(Path(tmp) / f"{slug}.craftbot"),
                label=f"{slug}.craftbot",
                timeout=DOWNLOAD_STALL_SECONDS,
                expected_sha256=pin["sha256"],
                deadline_seconds=DOWNLOAD_DEADLINE_SECONDS,
            )
            result = import_profile(path, mode="add")
    except Exception as exc:
        logger.warning(f"[ONBOARDING] Agent bundle {slug} was not installed: {exc}")
        return {"success": False, "slug": slug, "error": str(exc)}

    result["slug"] = slug
    if result.get("success"):
        logger.info(f"[ONBOARDING] Agent bundle {slug} imported")
    else:
        logger.warning(
            f"[ONBOARDING] Agent bundle {slug} import failed: {result.get('error')}"
        )
    return result
