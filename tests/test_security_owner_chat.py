"""Approvals in the chat app the owner writes from: the message they get,
and their answer arriving through the real Telegram listener."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from app.security import owner_chat
from app.security.approvals import ApprovalBroker, ApprovalRequest, Decision


def _request(**kw):
    now = time.time()
    data = dict(
        id="r1",
        session_id="s1",
        action_name="run_shell",
        action_display_name="Run Shell",
        effects=["execute"],
        reason="high_risk",
        reason_detail="",
        inputs={"command": "npm install left-pad"},
        created_at=now,
        expires_at=now + 300,
    )
    data.update(kw)
    return ApprovalRequest(**data)


def test_the_message_names_the_action_its_inputs_and_the_answers(monkeypatch):
    monkeypatch.setattr(owner_chat, "_language", lambda: "en")
    text = owner_chat.approval_text(_request())
    assert text.splitlines()[:2] == [
        "Run Shell needs your approval",
        "This action can run commands or code.",
    ]
    assert "command: npm install left-pad" in text
    assert text.endswith(
        "Reply with a number:\n1 · Allow once\n2 · Allow for this session\n3 · Deny\n"
        "No answer within 5 min counts as a deny."
    )
    risky = owner_chat.approval_text(_request(reason="risky_command", reason_detail="it deletes files"))
    assert "This command looks risky: it deletes files." in risky


def test_the_message_fits_every_platform(monkeypatch):
    monkeypatch.setattr(owner_chat, "_language", lambda: "en")
    text = owner_chat.approval_text(_request(inputs={f"k{i}": "x" * 2000 for i in range(5)}))
    assert len(text) <= 1900 and text.endswith("No answer within 5 min counts as a deny.")


def test_secrets_never_leave_for_the_chat_app(monkeypatch):
    from app.security import redact

    monkeypatch.setattr(owner_chat, "_language", lambda: "en")
    key = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
    own = "craftbot-own-key-value-123"
    monkeypatch.setattr(redact, "redactor", lambda message: message.replace(own, "***"))
    text = owner_chat.approval_text(
        _request(
            action_name="http_request",
            inputs={
                "headers": {"Authorization": f"Bearer {key}"},
                "env": {"OPENAI_API_KEY": key},
                "body": f"token={own}",
            },
        )
    )
    assert key not in text and own not in text
    assert "[REDACTED" in text and "token=***" in text


def test_a_cut_value_points_to_the_window(monkeypatch):
    monkeypatch.setattr(owner_chat, "_language", lambda: "en")
    text = owner_chat.approval_text(_request(inputs={"content": "x" * 2000}))
    assert "x" * 600 + "… (the CraftBot window shows the full value)" in text
    assert "x" * 601 not in text


def test_the_time_shown_is_the_time_left(monkeypatch):
    monkeypatch.setattr(owner_chat, "_language", lambda: "en")
    request = _request()
    # It waited its turn in the chat for four minutes.
    text = owner_chat.approval_text(request, now=request.created_at + 240)
    assert text.endswith("No answer within 1 min counts as a deny.")


def test_every_language_has_every_text():
    catalog = owner_chat._catalog()
    assert set(catalog) == {"en", "es", "id", "ja", "ko", "zh-CN", "zh-TW"}
    for strings in catalog.values():
        assert set(strings) == set(catalog["en"])
        assert set(strings["effects"]) == set(catalog["en"]["effects"])
        assert set(strings["outcome"]) == set(catalog["en"]["outcome"])


@pytest.mark.parametrize(
    "code, expected",
    [("ja", "ja"), ("zh-TW", "zh-TW"), ("zh_Hant", "zh-TW"), ("zh", "zh-CN"), ("pt-BR", "en")],
)
def test_the_interface_language_picks_the_text(monkeypatch, code, expected):
    import app.config

    monkeypatch.setattr(app.config, "get_ui_language", lambda: code)
    assert owner_chat._language() == expected


# ── answers through the real Telegram listener ──


@pytest.fixture
def telegram_owner(tmp_path, monkeypatch):
    from craftos_integrations.config import ConfigStore
    from craftos_integrations.service import update_config

    monkeypatch.setattr(ConfigStore, "project_root", tmp_path)
    ok, message = update_config("telegram_bot", {"self_user_ids": "1111"})
    assert ok, message


def _deliver(text, contact="1111"):
    """A Telegram message through the listener and the external-event
    handler; returns the payloads that reached the agent."""
    from app.agent_base import AgentBase
    from craftos_integrations.providers._shared import platform_message_payload
    from craftos_integrations.providers.telegram_bot.provider import TelegramBotProvider

    emitted, chats = [], []
    client = TelegramBotProvider().build_client({}, lambda c: None)

    async def capture_message(msg):
        emitted.append(platform_message_payload(msg))

    async def capture_chat(payload):
        chats.append(payload)

    client._message_callback = capture_message
    update = {
        "update_id": 7,
        "message": {
            "message_id": 55,
            "date": 1755000000,
            "text": text,
            "chat": {"id": int(contact), "type": "private"},
            "from": {"id": int(contact), "first_name": "Owner"},
        },
    }
    asyncio.run(client._process_update(update))
    payload = {**emitted[0], "account": "9002"}
    asyncio.run(
        AgentBase._handle_external_event(SimpleNamespace(_handle_chat_message=capture_chat), payload)
    )
    return chats


def _waiting(monkeypatch, channel="1111"):
    """A pending request asked in the owner's Telegram chat."""
    from app.security import approvals as approvals_module

    broker = ApprovalBroker()
    monkeypatch.setattr(approvals_module, "broker", broker)
    loop = asyncio.new_event_loop()
    future = loop.create_future()
    chat = owner_chat.OwnerChat("telegram_bot", "9002", channel, channel, "Telegram", True)
    broker._pending["r1"] = (_request(chat=chat), future)
    broker._asked[("telegram_bot", channel)] = "r1"
    return loop, future


def test_the_owners_answer_is_taken_and_not_sent_to_the_agent(telegram_owner, monkeypatch):
    loop, future = _waiting(monkeypatch)
    assert _deliver("1") == []
    loop.run_until_complete(asyncio.sleep(0))
    assert future.result() == Decision.ALLOW_ONCE
    loop.close()


def test_other_messages_and_other_people_reach_the_agent(telegram_owner, monkeypatch):
    loop, future = _waiting(monkeypatch)
    assert len(_deliver("what are you doing?")) == 1
    assert len(_deliver("1", contact="2222")) == 1  # not the owner
    loop.run_until_complete(asyncio.sleep(0))
    assert not future.done()
    loop.close()


def test_a_group_message_is_marked_as_a_group_chat():
    from app.agent_base import AgentBase

    chats = []

    async def capture_chat(payload):
        chats.append(payload)

    payload = {
        "source": "Discord",
        "integrationType": "discord",
        "contactId": "42",
        "contactName": "owner",
        "messageBody": "deploy it",
        "channelId": "guild-chan",
        "is_self_message": True,
        "raw": {"guild_id": "9", "is_group": True, "is_self_message": True},
    }
    asyncio.run(AgentBase._handle_external_event(SimpleNamespace(_handle_chat_message=capture_chat), payload))
    assert chats[0]["group_chat"] is True
