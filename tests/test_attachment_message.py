# -*- coding: utf-8 -*-
"""send_message_with_attachment's message goes the way send_message's does.

It is recorded in the session's event stream as an agent message carrying
its files, and the chat shows it, with the files, from that event. It used
to be put in the browser chat directly and never reached the stream, so the
missing-reply check read the run as ending without a reply and made the
agent send a second message. These tests pin:

* the message is an agent message in the stream, listing its files;
* it answers the user's message;
* the event's files survive persistence and reach the chat bubble.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agent_core.core.event_stream.event import Event, EventType
from agent_core.core.impl.event_stream.event_stream import EventStream
from app.state.state_manager import StateManager
from app.ui_layer.adapters.base import InterfaceAdapter
from app.ui_layer.components.types import Attachment
from app.ui_layer.events.transformer import EventTransformer


class _NoLLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def generate_response(self, *a, **kw):
        return "SUMMARY"


@pytest.fixture
def es(tmp_path):
    return EventStream(llm=_NoLLM(), temp_dir=tmp_path / "events")


@pytest.fixture
def send(monkeypatch, es):
    """do_chat_with_attachments over a real StateManager writing to ``es``."""
    import app.internal_action_interface as iai

    manager = SimpleNamespace(
        # to_memory is the manager's (EVENT_UNPROCESSED.md), not the stream's.
        log=lambda kind, message, task_id=None, to_memory=True, **kw: es.log(
            kind, message, **kw
        )
    )
    state = StateManager(event_stream_manager=manager)
    monkeypatch.setattr(state, "bump_event_stream", lambda: None)
    monkeypatch.setattr(iai.InternalActionInterface, "state_manager", state)
    monkeypatch.setattr(
        iai.InternalActionInterface,
        "_resolve_outbound_platform",
        staticmethod(lambda platform, session_id: None),
    )

    def _send(paths):
        return asyncio.run(
            iai.InternalActionInterface.do_chat_with_attachments(
                "Here is the chart.", paths, session_id="s1"
            )
        )

    return _send


def test_the_message_is_an_agent_message_listing_its_files(send, es, tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_text("png")

    result = send([str(chart)])

    assert result == {"success": True, "files_sent": 1, "errors": None}
    ev = es.tail_events[-1].event
    assert ev.event_type is EventType.AGENT_MESSAGE
    assert ev.attachments == [str(chart)]
    assert ev.message == f"Here is the chart.\n\n[Attachment: {chart}]"
    assert ev.display_message == "Here is the chart."


def test_it_answers_the_users_message(send, es, tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_text("png")
    es.log("user message", "chart please", event_type=EventType.USER_MESSAGE)
    assert es.answered_last_user_message() is False

    send([str(chart)])

    assert es.answered_last_user_message() is True


def test_a_missing_file_sends_nothing(send, es, tmp_path):
    before = len(es.tail_events)
    result = send([str(tmp_path / "gone.png")])
    assert result["success"] is False and len(es.tail_events) == before


def test_the_files_survive_persistence_and_reach_the_chat():
    ev = Event(
        message="Here is the chart.",
        kind="agent message",
        severity="INFO",
        event_type=EventType.AGENT_MESSAGE,
        attachments=["C:/w/chart.png"],
    )
    assert Event.from_dict(ev.to_dict()).attachments == ["C:/w/chart.png"]
    ui = EventTransformer.transform(ev, "s1")
    assert ui.data["attachments"] == ["C:/w/chart.png"]

    shown = []
    adapter = SimpleNamespace(
        chat_component=SimpleNamespace(append_message=lambda m: _record(shown, m)),
        _prepare_attachment=lambda path: Attachment(
            name="chart.png", path="chart.png", type="image/png", size=3, url="/x"
        ),
    )
    asyncio.run(
        InterfaceAdapter._display_chat_message(
            adapter,
            "Agent",
            "Here is the chart.",
            "agent",
            attachments=ui.data["attachments"],
        )
    )
    assert [a.name for a in shown[0].attachments] == ["chart.png"]


async def _record(shown, message):
    shown.append(message)
