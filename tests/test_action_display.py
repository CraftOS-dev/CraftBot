# -*- coding: utf-8 -*-
"""Every action says which icon its line in the chat shows.

The chat shows a run as one line: an icon (an integration's logo, or a
lucide icon), what the model said the call does (its decision's
"description"), and the action's name. The icon is declared on the action.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUCIDE_TYPES = (
    ROOT
    / "app/ui_layer/browser/frontend/node_modules/lucide-react/dist/lucide-react.d.ts"
)


@pytest.fixture(scope="module")
def registry():
    from agent_core.core.action_framework.loader import load_actions_from_directories
    from agent_core.core.action_framework.registry import registry_instance

    load_actions_from_directories(
        base_dir=str(ROOT), paths_to_scan=[os.path.join("app", "data", "action")]
    )
    return registry_instance


@pytest.fixture(scope="module")
def provider_ids():
    from craftos_integrations.providers import default_providers

    return {provider.id for provider in default_providers()}


def test_every_action_has_a_logo_or_a_real_icon(registry, provider_ids):
    icons = None
    if LUCIDE_TYPES.exists():
        icons = set(
            re.findall(
                r"declare const (\w+): LucideIcon;", LUCIDE_TYPES.read_text("utf-8")
            )
        )
    wrong = []
    for name, impls in registry.list_all_actions().items():
        meta = next(iter(impls.values())).metadata
        if meta.integration:
            if meta.integration not in provider_ids:
                wrong.append(f"{name}: unknown integration {meta.integration}")
        elif not meta.icon:
            wrong.append(f"{name}: neither integration nor icon")
        elif icons is not None and meta.icon not in icons:
            wrong.append(f"{name}: {meta.icon} is not a lucide icon")
    assert wrong == []


def test_the_chat_gets_the_icon_by_name(registry):
    from agent_core.core.action_framework import action_row_display

    assert action_row_display("web_search") == {"icon": "Search"}
    assert action_row_display("Web search") == action_row_display("web_search")
    assert action_row_display("List github issues") == {"integration": "github"}
    assert action_row_display("no_such_action") == {}
