# -*- coding: utf-8 -*-
"""The browser refetches a view when CraftBot says that its data changed. A
name only one side knows is never said or never heard: the view goes stale."""

import re
from pathlib import Path

from app.ui_layer.events.resource_changes import Resource

STORE = (
    Path(__file__).resolve().parent.parent
    / "app/ui_layer/browser/frontend/src/store/resources"
)


def test_the_browser_and_craftbot_use_the_same_resource_names():
    catalog = (STORE / "catalog.ts").read_text(encoding="utf-8")
    # "static": what never changes while CraftBot runs.
    waited_for = set(re.findall(r"resource: '([a-z_]+)'", catalog)) - {"static"}
    assert "security" in waited_for
    assert waited_for <= {resource.value for resource in Resource}
