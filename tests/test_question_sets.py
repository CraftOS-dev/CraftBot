"""Sets of questions the agent asks in chat (send_message's questions).

A set stays open until the user answers it (all answers delivered together)
or writes in the chat input instead, which closes it. While a set is open,
a new set is not delivered and the agent is warned in its event stream.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import FunctionType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agent_core.core.event_stream.event import EventType
from app.chat_questions import QUESTION_MAX_CHARS, checked_answers, normalize_questions
from app.data.action.send_message import send_message
from app.ui_layer.adapters.browser_adapter import BrowserAdapter, BrowserChatComponent
from app.ui_layer.controller.ui_controller import UIController
from app.usage.chat_storage import ChatStorage, StoredChatMessage

PLAN = {
    "question": "Which plan?",
    "options": ["Starter", "Pro"],
    "allowFreeText": True,
    "multiSelect": False,
}
SIZE = {
    "question": "Team size?",
    "options": ["1-5", "6-20"],
    "allowFreeText": False,
    "multiSelect": False,
}
TRIED = {
    "question": "What have you tried?",
    "options": ["Ads", "Posts", "Events"],
    "allowFreeText": True,
    "multiSelect": True,
}


def _runtime_send_message(input_data):
    """send_message as the action worker runs it: its source alone, with no
    module globals (anything it uses must be imported inside the body)."""
    isolated = FunctionType(
        send_message.__code__,
        {"__builtins__": __builtins__},
        send_message.__name__,
        send_message.__defaults__,
        send_message.__closure__,
    )
    return asyncio.run(isolated(input_data))


def _store_question_set(storage, message_id, session_id, questions, ts=1.0):
    storage.insert_message(
        StoredChatMessage(
            message_id,
            "CraftBot",
            "Some context",
            "agent",
            ts,
            session_id=session_id,
            questions=questions,
        )
    )


# ── The rules ──────────────────────────────────────────────────────────────


def test_a_set_is_cleaned_into_the_stored_shape():
    assert normalize_questions(
        [
            {"question": "  Which\nplan? ", "options": ["Starter", " Starter", "Pro"]},
            {
                "question": "Team size?",
                "options": ["1-5", "6-20"],
                "allow_free_text": False,
            },
            {
                "question": "What have you tried?",
                "options": ["Ads", "Posts", "Events"],
                "multi_select": True,
            },
        ]
    ) == [PLAN, SIZE, TRIED]
    assert normalize_questions(None) == [] and normalize_questions([]) == []


@pytest.mark.parametrize(
    "raw,reason",
    [
        ("Which plan?", "must be a list"),
        (
            [{"question": f"Q{i}?", "options": ["a", "b"]} for i in range(5)],
            "at most 4",
        ),
        (
            [{"question": "x" * (QUESTION_MAX_CHARS + 1), "options": ["a", "b"]}],
            "limit is 120",
        ),
        ([{"question": " ", "options": ["a", "b"]}], "no question text"),
        ([{"question": "Which?", "options": ["a", "a "]}], "2 to 5 distinct"),
        (
            [{"question": "Which?", "options": [str(i) for i in range(6)]}],
            "2 to 5 distinct",
        ),
        ([{"question": "Which?"}], "list of options"),
    ],
)
def test_a_set_that_breaks_a_rule_is_refused_with_the_reason(raw, reason):
    with pytest.raises(ValueError, match=reason):
        normalize_questions(raw)
    out = asyncio.run(
        send_message({"message": "m", "questions": raw, "simulated_mode": True})
    )
    assert out["status"] == "error" and reason in out["message"]
    assert out["end_turn"] is False


def test_answers_must_fit_their_set():
    assert checked_answers([PLAN, SIZE], [["Pro"], None]) == [["Pro"], None]
    assert checked_answers([PLAN, SIZE], [["Something typed"], [" 1-5 "]]) == [
        ["Something typed"],
        ["1-5"],
    ]
    assert checked_answers([PLAN, SIZE], [["  "], []]) == [None, None]
    # A checklist takes several picks and one typed answer, in the order given.
    assert checked_answers([TRIED], [["Posts", "Ads", "Cold email", "Ads"]]) == [
        ["Posts", "Ads", "Cold email"]
    ]
    # Several picks on a one-answer question, two typed answers, a typed
    # answer where only the options are valid, the wrong count or shape.
    assert checked_answers([PLAN, SIZE], [["Pro", "Starter"], None]) is None
    assert checked_answers([TRIED], [["Ads", "Cold email", "Webinars"]]) is None
    assert checked_answers([PLAN, SIZE], [["Pro"], ["Fifty"]]) is None
    assert checked_answers([PLAN, SIZE], [["Pro"]]) is None
    assert checked_answers([PLAN, SIZE], ["Pro", None]) is None
    assert checked_answers([PLAN, SIZE], "Pro") is None


# ── One open set per session ──────────────────────────────────────────────


@pytest.fixture
def chat_storage(tmp_path, monkeypatch):
    import app.usage.chat_storage as module

    storage = ChatStorage(str(tmp_path / "chat.db"))
    monkeypatch.setattr(module, "_chat_storage", storage)
    return storage


@pytest.fixture
def agent_interface(monkeypatch):
    from app.internal_action_interface import InternalActionInterface

    log = Mock()
    monkeypatch.setattr(
        InternalActionInterface,
        "state_manager",
        SimpleNamespace(event_stream_manager=SimpleNamespace(log=log)),
    )
    do_chat = AsyncMock()
    monkeypatch.setattr(InternalActionInterface, "do_chat", do_chat)
    return SimpleNamespace(log=log, do_chat=do_chat)


def test_new_questions_are_not_delivered_while_a_set_is_open(
    chat_storage, agent_interface
):
    _store_question_set(chat_storage, "asked", "chat-a", [PLAN])
    out = _runtime_send_message(
        {
            "message": "One more thing",
            "questions": [{"question": "Ship it?", "options": ["Yes", "No"]}],
            "_session_id": "chat-a",
        }
    )
    assert out["status"] == "error" and out["end_turn"] is False
    assert not out.get("awaiting_answer")
    agent_interface.do_chat.assert_not_awaited()
    warning = agent_interface.log.call_args
    assert warning.kwargs["event_type"] == EventType.INTERNAL
    assert warning.kwargs["task_id"] == "chat-a"
    assert warning.args[2] == "WARN" and '"Which plan?"' in warning.args[1]


def test_questions_are_asked_when_no_set_is_open(chat_storage, agent_interface):
    # An answered set and another session's open set do not block this one.
    _store_question_set(chat_storage, "answered", "chat-a", [PLAN])
    chat_storage.record_question_response("answered", {"answers": [["Pro"]]})
    _store_question_set(chat_storage, "elsewhere", "chat-b", [PLAN])
    out = _runtime_send_message(
        {
            "message": "Before I start",
            "questions": [{"question": "Ship it?", "options": ["Yes", "No"]}],
            "_session_id": "chat-a",
        }
    )
    assert out == {"status": "ok", "end_turn": True, "awaiting_answer": True}
    kwargs = agent_interface.do_chat.call_args.kwargs
    assert kwargs["questions"] == [
        {
            "question": "Ship it?",
            "options": ["Yes", "No"],
            "allowFreeText": True,
            "multiSelect": False,
        }
    ]
    agent_interface.log.assert_not_called()


def test_a_message_without_questions_is_sent_while_a_set_is_open(
    chat_storage, agent_interface
):
    _store_question_set(chat_storage, "asked", "chat-a", [PLAN])
    out = _runtime_send_message(
        {"message": "Still working", "continue_work": True, "_session_id": "chat-a"}
    )
    assert out["status"] == "ok"
    agent_interface.do_chat.assert_awaited_once()
    agent_interface.log.assert_not_called()


def test_only_the_first_response_to_a_set_counts(chat_storage):
    _store_question_set(chat_storage, "first", "chat-a", [PLAN], ts=1.0)
    _store_question_set(chat_storage, "second", "chat-a", [SIZE], ts=2.0)
    chat_storage.insert_message(
        StoredChatMessage("plain", "CraftBot", "Hi", "agent", 3.0, session_id="chat-a")
    )
    assert [m for m, _ in chat_storage.get_open_question_sets("chat-a")] == [
        "first",
        "second",
    ]
    assert chat_storage.record_question_response("first", {"answers": [["Pro"]]})
    assert not chat_storage.record_question_response(
        "first", {"answers": [["Starter"]]}
    )
    assert not chat_storage.record_question_response("plain", {"answers": [["x"]]})
    assert chat_storage.get_message_by_id("chat-a", "first").question_response == {
        "answers": [["Pro"]]
    }
    assert [m for m, _ in chat_storage.get_open_question_sets("chat-a")] == ["second"]


# ── The chat: answering and writing instead ───────────────────────────────


@pytest.fixture
def browser(tmp_path):
    storage = ChatStorage(str(tmp_path / "chat.db"))
    adapter = BrowserAdapter.__new__(BrowserAdapter)
    adapter._adapter_id = "browser"
    adapter._broadcast = AsyncMock()
    adapter._controller = SimpleNamespace(
        submit_question_answer=AsyncMock(),
        closed_questions_text=UIController.closed_questions_text,
    )
    chat = BrowserChatComponent.__new__(BrowserChatComponent)
    chat._adapter, chat._storage, chat._messages, chat._trim_at = (
        adapter,
        storage,
        [],
        500,
    )
    chat._db = ThreadPoolExecutor(max_workers=1)
    adapter._chat = chat
    yield adapter, storage
    chat._db.shutdown()


def _broadcast_responses(adapter):
    return [
        call.args[0]["data"]
        for call in adapter._broadcast.call_args_list
        if call.args[0]["type"] == "question_answered"
    ]


def test_answers_are_recorded_shown_and_handed_over_once(browser):
    adapter, storage = browser
    _store_question_set(storage, "asked", "chat-a", [PLAN, TRIED])
    asyncio.run(
        adapter._handle_question_response(
            "chat-a", "asked", [["Pro"], ["Ads", "Events"]]
        )
    )
    asyncio.run(
        adapter._handle_question_response("chat-a", "asked", [["Starter"], None])
    )

    first = {"answers": [["Pro"], ["Ads", "Events"]]}
    assert storage.get_message_by_id("chat-a", "asked").question_response == first
    adapter._controller.submit_question_answer.assert_awaited_once_with(
        [PLAN, TRIED], [["Pro"], ["Ads", "Events"]], "chat-a", adapter_id="browser"
    )
    # Both submits show every client what the set holds: the first answers.
    assert (
        _broadcast_responses(adapter)
        == [{"sessionId": "chat-a", "messageId": "asked", "response": first}] * 2
    )


def test_answers_that_do_not_fit_leave_the_set_open(browser):
    adapter, storage = browser
    _store_question_set(storage, "asked", "chat-a", [PLAN, SIZE])
    asyncio.run(
        adapter._handle_question_response("chat-a", "asked", [["Pro"], ["Fifty"]])
    )
    asyncio.run(
        adapter._handle_question_response("chat-b", "asked", [["Pro"], ["1-5"]])
    )
    assert storage.get_message_by_id("chat-a", "asked").question_response is None
    adapter._controller.submit_question_answer.assert_not_awaited()
    assert _broadcast_responses(adapter) == []


def test_writing_in_the_chat_closes_the_open_set(browser):
    adapter, storage = browser
    _store_question_set(storage, "asked", "chat-a", [PLAN, SIZE])
    text = asyncio.run(
        adapter._close_open_questions("chat-a", "Let us talk about pricing")
    )

    assert text.endswith("\nLet us talk about pricing")
    assert '"Which plan?" | "Team size?"' in text and "closed" in text
    closed = {"answers": [None, None], "closed": True}
    assert storage.get_message_by_id("chat-a", "asked").question_response == closed
    assert _broadcast_responses(adapter) == [
        {"sessionId": "chat-a", "messageId": "asked", "response": closed}
    ]
    # Nothing open any more: the next message reaches the agent as written,
    # and a late answer to the closed set changes nothing.
    assert asyncio.run(adapter._close_open_questions("chat-a", "Next")) == "Next"
    asyncio.run(
        adapter._handle_question_response("chat-a", "asked", [["Pro"], ["1-5"]])
    )
    adapter._controller.submit_question_answer.assert_not_awaited()


# ── What the user and the agent read ──────────────────────────────────────


def test_the_answers_read_as_one_message():
    assert UIController.answers_bubble_text([PLAN], [["Pro"]]) == "Pro"
    assert UIController.question_answer_text([PLAN], [["Pro"]]) == (
        '[ANSWERING YOUR QUESTION "Which plan?"] Pro'
    )
    assert UIController.answers_bubble_text(
        [PLAN, TRIED], [["Pro"], ["Ads", "Posts"]]
    ) == ("Which plan? **Pro**\nWhat have you tried? **Ads, Posts**")
    assert UIController.answers_bubble_text([PLAN, SIZE], [["Pro"], None]) == (
        "Which plan? **Pro**"
    )
    assert UIController.question_answer_text(
        [PLAN, TRIED, SIZE], [["Pro"], ["Ads", "Posts"], None]
    ) == (
        '[ANSWERING YOUR QUESTIONS]\n1. "Which plan?": Pro\n'
        '2. "What have you tried?": Ads | Posts\n3. "Team size?": (skipped)'
    )
    skipped = UIController.answers_bubble_text([PLAN, SIZE], [None, None])
    assert skipped and "Which plan?" not in skipped


def test_an_answer_wakes_the_agent_with_the_marked_copy():
    agent = SimpleNamespace(_handle_chat_message=AsyncMock())
    controller = UIController.__new__(UIController)
    controller._agent = agent
    controller._event_bus = SimpleNamespace(emit=Mock())
    asyncio.run(
        controller.submit_question_answer([PLAN, SIZE], [["Pro"], ["1-5"]], "chat-a")
    )
    payload = agent._handle_chat_message.call_args.args[0]
    assert payload["session_id"] == "chat-a"
    assert payload["text"].startswith("[ANSWERING YOUR QUESTIONS]")
    bubble = controller._event_bus.emit.call_args_list[-1].args[0]
    assert bubble.data["message"] == "Which plan? **Pro**\nTeam size? **1-5**"
