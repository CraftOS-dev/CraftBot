# -*- coding: utf-8 -*-
"""Every chat message has an id of its own, also when several chats get one in
the same moment. Storage keeps one message for each id: with equal ids the
later message took the place of the earlier one, in another chat."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.ui_layer.adapters.browser_adapter import BrowserChatComponent
from app.ui_layer.components.types import ChatMessage
from app.usage.chat_storage import ChatStorage


def test_messages_of_the_same_moment_are_all_kept(tmp_path, monkeypatch):
    storage = ChatStorage(str(tmp_path / "chat.db"))
    monkeypatch.setattr("app.usage.chat_storage.get_chat_storage", lambda: storage)

    async def broadcast(message):
        pass

    async def scenario():
        chat = BrowserChatComponent(SimpleNamespace(_broadcast=broadcast))
        await asyncio.gather(
            *(
                chat.append_message(
                    ChatMessage("You", f"Task {n}", "user", 5.0, session_id=f"chat-{n}")
                )
                for n in range(10)
            )
        )

    asyncio.run(scenario())
    for n in range(10):
        (kept,) = storage.get_recent_messages(f"chat-{n}")
        assert kept.content == f"Task {n}"
