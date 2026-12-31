"""A card's Send button, end to end: the real action, security gate, ledger and
Gmail provider, with only the network replaced, so nothing is sent."""

import asyncio
import base64
import email
import time
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from agent_core.core.database_interface import DatabaseInterface
from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.action.library import ActionLibrary
from agent_core.core.impl.action.manager import ActionManager
from app.chat_card_press import press
from app.chat_cards import make_card
from app.security import audit
from app.security.gate import SecurityGate
from app.triggers.activity_log import ActivityLog, ActivityLogGuard
from app.usage.chat_storage import ChatStorage, StoredChatMessage

DRAFT = {
    "buttons": [
        {
            "label": "Send",
            "action": "send_gmail",
            "params": {"to": "priya@x.com", "subject": "Report", "body": "Hi Priya", "cc": "boss@x.com"},
        }
    ]
}


@pytest.fixture
def gmail(tmp_path, monkeypatch):
    """Gmail with two accounts, whose requests are kept instead of sent."""
    import app.data.action.integrations.craftbot_adapter  # noqa: F401
    import app.integrations as bootstrap
    import craftos_integrations.core.storage as storage_module

    monkeypatch.setattr(
        bootstrap, "FileCredentialStore", lambda: storage_module.FileCredentialStore(root=tmp_path / "creds")
    )
    bootstrap.reset_system()
    system = bootstrap.get_system()
    for who in ("me@home.com", "me@work.com"):
        system.accounts.upsert_account(
            "gmail", who, {"email": who, "access_token": f"tok-{who}", "token_expiry": time.time() + 9999}
        )
    system.accounts.set_alias("gmail", "me@work.com", "work")
    requests, answers = [], []

    def request(method, url, **kw):
        requests.append((method, url, kw))
        answer = answers.pop(0) if answers else httpx.Response(200, json={"id": "sent-1"})
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx, "request", request)
    yield SimpleNamespace(system=system, requests=requests, answers=answers)
    bootstrap.reset_system()


@pytest.fixture
def chat(tmp_path, gmail, monkeypatch):
    recorded, logged = [], []
    monkeypatch.setattr(audit, "record", lambda event, **kw: recorded.append((event, kw.get("outcome"))))
    events = SimpleNamespace(
        log=lambda kind, message, severity="INFO", **kw: logged.append((kw.get("event_type"), message)) or 0,
        has_stream=lambda _id: True,
        get_stream_by_id=lambda _id: SimpleNamespace(temp_dir=tmp_path),
    )
    db = DatabaseInterface.__new__(DatabaseInterface)
    library = ActionLibrary(Mock(), db_interface=db)
    manager = ActionManager(
        library, Mock(), Mock(), events, Mock(), Mock(),
        idempotency_guard=ActivityLogGuard(ActivityLog(str(tmp_path / "ledger.db"))),
    )
    manager.set_action_gate(SecurityGate())
    storage = ChatStorage(str(tmp_path / "chat.db"))
    agent = SimpleNamespace(action_library=library, action_manager=manager, event_stream_manager=events)

    def show(raw=DRAFT):
        card = make_card(raw)
        storage.insert_message(
            StoredChatMessage(card["id"], "CraftBot", "Here.", "agent", 1.0, session_id="main", card=card)
        )
        return card["id"]

    async def push(card_id, values=None):
        async def run_storage(fn, *a, **kw):
            return fn(*a, **kw)

        async def noop(*_):
            pass

        await press(
            {"sessionId": "main", "cardId": card_id, "button": 0, "values": values},
            agent=agent, storage=storage, run_storage=run_storage, show=noop, reply=noop,
        )
        return storage.get_card("main", card_id)["state"]

    return SimpleNamespace(
        show=show, push=push, recorded=recorded, logged=logged, gmail=gmail,
        words=lambda card_id: storage.get_card("main", card_id)["text"],
    )


def _sent(gmail):
    ((method, url, kw),) = gmail.requests
    assert method == "POST" and url.endswith("/messages/send")
    return email.message_from_bytes(base64.urlsafe_b64decode(kw["json"]["raw"])), kw["headers"]


def test_the_email_that_leaves_is_the_one_on_the_card(chat):
    card_id = chat.show()
    # Another account becoming primary does not change what the card said.
    chat.gmail.system.accounts.set_primary("gmail", "work")
    state = asyncio.run(chat.push(card_id, {"subject": "Report, final"}))
    assert state["status"] == "done"
    message, headers = _sent(chat.gmail)
    assert (message["To"], message["Cc"], message["Subject"]) == ("priya@x.com", "boss@x.com", "Report, final")
    assert headers["Authorization"] == "Bearer tok-me@home.com"
    # The agent's own log of the run, and the audit log, have it.
    assert "user_pressed_card" in [outcome for _, outcome in chat.recorded]
    kinds = [kind for kind, _ in chat.logged]
    assert EventType.ACTION_START in kinds and EventType.ACTION_END in kinds


def test_the_email_leaves_from_the_account_the_user_picked(chat):
    state = asyncio.run(chat.push(chat.show(), {"account": "me@work.com"}))
    assert state["status"] == "done"
    assert _sent(chat.gmail)[1]["Authorization"] == "Bearer tok-me@work.com"


def test_a_dropped_connection_may_have_sent_it(chat):
    chat.gmail.answers.append(httpx.ReadTimeout("The read operation timed out"))
    card_id = chat.show()
    assert asyncio.run(chat.push(card_id))["status"] == "unknown"
    assert "may have happened" in chat.words(card_id)


def test_an_error_from_gmail_can_be_tried_again(chat):
    chat.gmail.answers.append(httpx.Response(403, text="forbidden"))
    card_id = chat.show()
    state = asyncio.run(chat.push(card_id))
    assert state["status"] == "failed" and "403" in state["error"]
    assert asyncio.run(chat.push(card_id))["status"] == "done"


def test_the_same_email_from_a_second_card_is_not_sent_twice(chat):
    first, second = chat.show(), chat.show()
    asyncio.run(chat.push(first))
    state = asyncio.run(chat.push(second))
    assert len(chat.gmail.requests) == 1
    assert state["status"] == "done" and "not done twice" in state["error"]


def test_an_unconnected_app_never_reaches_the_user(chat, gmail):
    with pytest.raises(ValueError, match="Connect it first"):
        chat.show({"buttons": [{"label": "Post", "action": "send_slack_message", "params": {"channel": "c", "text": "t"}}]})
