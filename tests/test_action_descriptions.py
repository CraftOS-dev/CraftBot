# -*- coding: utf-8 -*-
"""An action's line in the chat is what the model said the call does.

Each action of a decision carries a "description" (past tense, for the
user). It travels with the run, not through the prompt: AgentStep.prepare
returns it beside the run id, ActionManager logs it on the action_start
event, the UI turns that into the row's description, and the activity
store keeps it, so a reloaded chat shows the same line.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core.core.event_stream.event import Event, EventType
from agent_core.core.impl.action.step import AgentStep
from app.ui_layer.adapters.browser_adapter import BrowserActionPanelComponent
from app.ui_layer.components.types import ActionItem
from app.ui_layer.events.transformer import EventTransformer
from app.usage.action_storage import ActionStorage, StoredActionItem

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def registry():
    from agent_core.core.action_framework.loader import load_actions_from_directories

    load_actions_from_directories(
        base_dir=str(ROOT), paths_to_scan=[os.path.join("app", "data", "action")]
    )


def _step():
    library = SimpleNamespace(
        retrieve_action=lambda name: SimpleNamespace(name=name, chain_group=None)
    )
    return AgentStep(Mock(), library, Mock())


def test_prepare_returns_each_actions_description_beside_its_run_id():
    decisions = [
        {
            "action_name": "web_search",
            "description": "  Searched for the venue \n(and its hours)",
            "parameters": {"query": "x"},
            "_run_id": "r1",
        },
        {"action_name": "web_fetch", "parameters": {"url": "y"}},
    ]
    prepared, run_ids, descriptions = _step().prepare(decisions, "s1")
    assert [action.name for action, _ in prepared] == ["web_search", "web_fetch"]
    assert run_ids == ["r1", None]
    # One trimmed line, as the chat shows it; None when the model gave none.
    assert descriptions == ["Searched for the venue", None]


def test_the_action_start_event_gives_the_row_its_description():
    event = Event(
        message="Running action write_file with input: {}.",
        kind="action_start",
        severity="INFO",
        event_type=EventType.ACTION_START,
        action_name="write_file",
        action_id="r1",
        action_input={"file_path": "a.html"},
        action_description="Built the pricing table",
    )
    ui = EventTransformer.transform(event, session_id="s1")
    assert ui.data["description"] == "Built the pricing table"
    # The description stays out of what the model reads.
    assert "Built the pricing table" not in event.message
    assert Event.from_dict(event.to_dict()).action_description == (
        "Built the pricing table"
    )


def test_an_action_row_carries_its_description_and_icon(registry):
    item = ActionItem(
        id="r1",
        name="Web search",
        status="running",
        item_type="action",
        description="Searched for the venue",
    )
    payload = BrowserActionPanelComponent._item_payload(item)
    assert payload["description"] == "Searched for the venue"
    assert payload["icon"] == "Search"
    assert "displayParam" not in payload


def test_the_activity_store_keeps_the_description(tmp_path):
    storage = ActionStorage(db_path=str(tmp_path / "actions.db"))
    storage.save_item(
        StoredActionItem(
            id="r1",
            name="Write file",
            status="completed",
            item_type="action",
            session_id="s1",
            created_at=1.0,
            description="Built the pricing table",
        )
    )
    (stored,) = storage.get_recent_items_by_session()
    assert stored.description == "Built the pricing table"


def test_a_feed_without_descriptions_is_replaced(tmp_path):
    path = tmp_path / "actions.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE action_items (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
            "status TEXT NOT NULL, item_type TEXT NOT NULL, session_id TEXT NOT NULL, "
            "created_at REAL NOT NULL, completed_at REAL, input_json TEXT, "
            "output_json TEXT, error_message TEXT)"
        )
        conn.execute(
            "INSERT INTO action_items VALUES "
            "('old', 'Web search', 'completed', 'action', 's1', 1.0, 2.0, NULL, NULL, NULL)"
        )
    storage = ActionStorage(db_path=str(path))
    assert storage.get_recent_items_by_session() == []
