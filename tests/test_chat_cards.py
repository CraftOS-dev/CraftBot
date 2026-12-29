"""The show_card action: what the agent sends is checked before the chat gets it."""

import asyncio
from types import SimpleNamespace

import pytest

import app.data.action.show_card  # noqa: F401  (registers the action)
from agent_core.core.action_framework.registry import ActionRegistry
from agent_core.core.event_stream.event import Event
from agent_core.core.impl.action.executor import ActionExecutor
from agent_core.core.impl.event_stream.manager import EventStreamManager
from app.chat_cards import make_card, ready, ready_email
from app.internal_action_interface import InternalActionInterface
from app.state.state_manager import StateManager
from app.ui_layer.adapters.browser_adapter import BrowserAdapter, BrowserChatComponent
from app.ui_layer.events.transformer import EventTransformer
from app.usage.chat_storage import ChatStorage, StoredChatMessage

COMPARISON = {
    "options": ["Plan A", "Plan B"],
    "rows": [
        {"label": "Price", "values": ["$20", 12], "best": "Plan B"},
        {"label": "Works offline", "values": [True, False], "best": ["Plan A"]},
    ],
    "pick": "Plan A",
    "reason": "You work offline.",
}


def test_numbers_card_keeps_the_data_and_is_not_an_output_page():
    card = make_card(
        "numbers", {"items": [{"label": "Orders", "value": 128, "trend": "up"}]}
    )
    assert card["closed"] is True
    assert card["title"] == "Key numbers"
    assert card["card"]["type"] == "numbers"
    assert card["card"]["data"]["items"] == [
        {"label": "Orders", "value": "128", "note": "", "trend": "up"}
    ]


def test_comparison_card_turns_option_names_into_positions():
    data = make_card("comparison", COMPARISON)["card"]["data"]
    assert data["pick"] == 0
    assert [row["best"] for row in data["rows"]] == [[1], [0]]
    assert data["rows"][0]["values"] == ["$20", "12"]
    assert data["rows"][1]["values"] == [True, False]


@pytest.mark.parametrize(
    "card_type, data, problem",
    [
        ("map", {}, "type must be one of"),
        (["numbers"], {}, "type must be one of"),
        ("numbers", None, "data must be an object"),
        ("numbers", {"items": []}, "list of 1 to 4"),
        ("numbers", {"items": [{"label": "A"}]}, r"items\[1\].value is missing"),
        ("numbers", {"items": [{"label": "A", "value": "9" * 25}]}, "longer than 24"),
        ("comparison", {**COMPARISON, "options": ["A"]}, "list of 2 to 3"),
        ("comparison", {**COMPARISON, "options": ["A", "A"]}, "different names"),
        ("comparison", {**COMPARISON, "pick": "Plan C"}, "must use names from options"),
        (
            "comparison",
            {**COMPARISON, "rows": [{"label": "Price", "values": ["$20"]}]},
            "one value for each option",
        ),
    ],
)
def test_wrong_data_is_refused_with_a_reason(card_type, data, problem):
    with pytest.raises(ValueError, match=problem):
        make_card(card_type, data)


def _run(monkeypatch, params):
    """Run the registered action the way CraftBot does, on a real event stream."""
    streams = EventStreamManager(llm=SimpleNamespace())
    stream = streams.create_stream("s1")
    manager = StateManager(streams)
    monkeypatch.setattr(manager, "bump_event_stream", lambda: None)
    monkeypatch.setattr(InternalActionInterface, "state_manager", manager)
    show_card = ActionRegistry().find_action_by_name("show_card")
    result = asyncio.run(
        ActionExecutor().execute_atomic_action(
            SimpleNamespace(**show_card), {**params, "_session_id": "s1"}
        )
    )
    return result, stream.as_list()


def test_message_and_card_arrive_together_and_survive_a_reload(tmp_path, monkeypatch):
    result, events = _run(
        monkeypatch,
        {"message": "Plan A fits you.", "type": "comparison", "data": COMPARISON},
    )
    assert result["status"] == "ok"
    assert result["end_turn"] is True
    sent = EventTransformer.transform(
        Event.from_dict(events[-1].to_dict()), session_id="s1"
    )
    assert sent.data["message"] == "Plan A fits you."
    storage = ChatStorage(str(tmp_path / "chat.db"))
    storage.insert_message(
        StoredChatMessage(
            message_id="m1",
            sender="CraftBot",
            content="Plan A fits you.",
            style="agent",
            timestamp=1,
            session_id="s1",
            ui_artifact=sent.data["ui_artifact"],
        )
    )
    restored = BrowserChatComponent._stored_to_chat_message(
        storage.get_recent_messages(session_id="s1")[0]
    ).to_dict()
    assert restored["uiArtifact"]["card"]["type"] == "comparison"
    assert restored["uiArtifact"]["card"]["data"]["pick"] == 0


def test_wrong_data_shows_nothing_and_the_agent_goes_on(monkeypatch):
    result, events = _run(
        monkeypatch, {"message": "Hi", "type": "numbers", "data": {"items": []}}
    )
    assert events == []
    assert result["status"] == "error"
    assert result["end_turn"] is False
    assert "send_message" in result["message"]


@pytest.mark.parametrize("data", [{}, {"to": "a@example.com"}, {"body": "Hi"}])
def test_email_card_opens_with_whatever_is_known(data):
    card = make_card("email", data)["card"]["data"]
    assert card["status"] == "open"
    assert {k: v for k, v in card.items() if v and k != "status"} == data


@pytest.mark.parametrize(
    "to", ["", "priya", "a@example.com, b", "a@example.com\nBcc: c@d.ef"]
)
def test_email_needs_real_addresses(to):
    with pytest.raises(ValueError, match="valid email"):
        ready_email({"to": to, "subject": "Hi", "body": ""})


def test_email_subject_stays_one_line():
    email = ready_email({"to": "a@example.com", "subject": "Hi\nBcc: x@y.zz"})
    assert email["subject"] == "Hi Bcc: x@y.zz"


class _EmailChat:
    """The parts of the browser adapter that an email card uses."""

    def __init__(self, tmp_path, monkeypatch, result):
        self.sent, self.told, self.shown = [], [], []
        self.storage = ChatStorage(str(tmp_path / "chat.db"))
        artifact = make_card("email", {"subject": "Hi"})
        self.card_id = artifact["id"]
        self.storage.insert_message(
            StoredChatMessage(
                message_id="m1",
                sender="CraftBot",
                content="Here it is.",
                style="agent",
                timestamp=1,
                session_id="s1",
                ui_artifact=artifact,
            )
        )

        async def execute(provider, operation, payload, account=None):
            await asyncio.sleep(0.01)
            self.sent.append((provider, operation, payload))
            return result

        async def run_storage(function, *args):
            return function(*args)

        async def broadcast(message):
            self.shown.append(message["data"]["artifact"]["card"]["data"]["status"])

        monkeypatch.setattr(
            "app.integrations.get_system", lambda: SimpleNamespace(execute=execute)
        )
        self.adapter = SimpleNamespace(
            _chat=SimpleNamespace(
                _storage=self.storage, _messages=[], run_storage=run_storage
            ),
            _broadcast=broadcast,
            _controller=SimpleNamespace(
                agent=SimpleNamespace(
                    event_stream_manager=SimpleNamespace(
                        log=lambda kind, text, **_: self.told.append(text)
                    )
                )
            ),
        )

    async def answer(self, decision, **email):
        await BrowserAdapter._handle_chat_card_answer(
            self.adapter,
            {
                "sessionId": "s1",
                "cardId": self.card_id,
                "decision": decision,
                "values": email,
            },
        )

    def status(self):
        message = self.storage.get_recent_messages(session_id="s1")[0]
        return message.ui_artifact["card"]["data"]["status"]


EMAIL = {"to": "a@example.com", "subject": "Hi", "body": "Hello"}


def test_send_on_the_card_sends_what_it_shows_once(tmp_path, monkeypatch):
    chat = _EmailChat(tmp_path, monkeypatch, {"status": "success"})

    async def double_click():
        await asyncio.gather(chat.answer("send", **EMAIL), chat.answer("send", **EMAIL))
        await chat.answer("send", **EMAIL)

    asyncio.run(double_click())
    assert chat.sent == [("gmail", "send_gmail", EMAIL)]
    assert chat.shown == ["sending", "sent"]
    assert chat.status() == "sent"
    assert "a@example.com" in chat.told[0]


def test_a_failed_email_can_be_sent_again(tmp_path, monkeypatch):
    chat = _EmailChat(
        tmp_path, monkeypatch, {"status": "error", "message": "Gmail is not connected"}
    )
    asyncio.run(chat.answer("send", **EMAIL))
    assert chat.status() == "failed"
    asyncio.run(chat.answer("send", **EMAIL))
    assert len(chat.sent) == 2


def test_nothing_is_sent_when_discarded_or_without_an_address(tmp_path, monkeypatch):
    chat = _EmailChat(tmp_path, monkeypatch, {"status": "success"})
    asyncio.run(chat.answer("send", to="", subject="Hi", body=""))
    assert chat.status() == "failed"
    asyncio.run(chat.answer("discard"))
    asyncio.run(chat.answer("send", **EMAIL))
    assert chat.sent == []
    assert chat.status() == "discarded"


@pytest.mark.parametrize(
    "card_type, data",
    [
        ("chart", {"kind": "bar", "labels": ["Sep", "Oct"], "values": [12000, 15.5]}),
        ("table", {"columns": ["A", "B"], "rows": [["x", 1], ["y", None]]}),
        ("links", {"items": [{"title": "Docs", "url": "https://example.com/a"}]}),
        (
            "issue",
            {
                "app": "github",
                "title": "Fix it",
                "url": "https://github.com/a/b/pull/1",
                "state": "open",
            },
        ),
        ("form", {"fields": [{"label": "From"}, {"label": "Date", "kind": "date"}]}),
        ("event", {}),
        ("message", {"app": "WhatsApp"}),
        ("mascot", {"mood": "happy"}),
    ],
)
def test_other_cards_take_what_the_action_describes(card_type, data):
    assert make_card(card_type, data)["card"]["type"] == card_type


@pytest.mark.parametrize(
    "card_type, data, problem",
    [
        (
            "chart",
            {"kind": "pie", "labels": ["a", "b"], "values": [1, 2]},
            "bar or line",
        ),
        ("chart", {"kind": "bar", "labels": ["a", "b"], "values": ["1", 2]}, "numbers"),
        (
            "table",
            {"columns": ["A", "B"], "rows": [["x"]]},
            "one value for each column",
        ),
        ("links", {"items": [{"title": "x", "url": "javascript:alert(1)"}]}, "https"),
        ("form", {"fields": [{"label": "GitHub token"}]}, "secret"),
        ("form", {"fields": [{"label": "Password"}]}, "secret"),
        ("connect", {"app": "nope", "reason": "x"}, "no integration"),
    ],
)
def test_other_cards_refuse_wrong_data(card_type, data, problem):
    with pytest.raises(ValueError, match=problem):
        make_card(card_type, data)


def test_connect_card_only_for_an_app_that_is_not_connected(monkeypatch):
    connected = False
    monkeypatch.setattr(
        "craftos_integrations.service.is_connected", lambda _: connected
    )
    data = {"app": "Google Calendar", "reason": "To add your meeting"}
    assert make_card("connect", data)["card"]["data"]["app"] == "google_calendar"
    connected = True
    with pytest.raises(ValueError, match="already connected"):
        make_card("connect", data)


EVENT = {"name": "Sync", "date": "2026-12-30", "start": "16:00", "end": "16:30"}


def test_event_button_adds_it_and_invites_people():
    todo = ready("event", {**EVENT, "people": "a@example.com"})
    assert todo.operation == "create_google_calendar_event"
    assert todo.payload["send_updates"] == "all"
    data = todo.payload["event_data"]
    assert data["start"]["dateTime"].startswith("2026-12-30T16:00:00")
    assert data["attendees"] == [{"email": "a@example.com"}]
    assert ready("event", EVENT).payload["send_updates"] == "none"


@pytest.mark.parametrize(
    "change", [{"name": ""}, {"date": "soon"}, {"end": "15:00"}, {"people": "bob"}]
)
def test_event_button_checks_the_event(change):
    with pytest.raises(ValueError):
        ready("event", {**EVENT, **change})


def test_a_card_without_a_server_action_does_nothing():
    with pytest.raises(ValueError):
        ready("chart", {})
