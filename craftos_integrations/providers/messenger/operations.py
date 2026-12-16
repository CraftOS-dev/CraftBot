"""Facebook Messenger operations: the agent-facing surface of one account.

Sets: ``messenger_messages`` (send, files, forward, reactions, edits,
unsend, typing, read marks), ``messenger_chats`` (chat list, reading,
search, attachments, message requests), ``messenger_people`` (finding
people, profiles, blocking), ``messenger_groups`` (members, names,
nicknames, emoji, themes, admins) and ``messenger_account`` (connection
status and Messenger Notes). The ``messenger`` umbrella holds the everyday
set.

Who: ``to``, ``chat`` and ``person`` take a name from your chats, a Facebook
id, or ``me`` for your own chat (where you talk to the agent).

Intentionally NOT exposed:
- Creating group chats and adding or removing members: no endpoint in the
  library this integration runs on.
- Calls, stories and Marketplace: outside messaging.
- Facebook posts, friends and profile changes: a personal Facebook account
  is far more sensitive than a chat; this integration stays inside Messenger.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_TO = {
    "type": "string",
    "required": True,
    "description": (
        "Who: a name from your chats, a Facebook id (person or group chat), "
        "or 'me' for your own chat."
    ),
    "example": "Ada Lovelace",
}
_CHAT = {**_TO, "description": "The chat: " + _TO["description"]}
_PERSON = {
    "type": "string",
    "required": True,
    "description": "The person: a name from your chats or their Facebook id.",
    "example": "100012345678",
}
_MESSAGE_ID = {
    "type": "string",
    "required": True,
    "description": "Message id, from an incoming message or read_messenger_chat.",
    "example": "mid.$cAAAB1x2y3z",
}
_REPLY_TO = {
    "type": "string",
    "required": False,
    "description": "Optional message id to reply to (quoted above your message).",
    "example": "mid.$cAAAB1x2y3z",
}
_LIMIT = {
    "type": "integer",
    "required": False,
    "description": "Most results to return (up to 100).",
    "example": 20,
}

_EVERYDAY = "messenger"


def build_operations() -> List[Operation]:
    return [
        # ── messenger_messages ──────────────────────────────────────────
        client_op(
            "send_messenger_message",
            "send_text",
            description=(
                "Send a Messenger message from your account to a person or group "
                "chat, or to yourself with to='me'. Optional reply_to quotes a "
                "message (to can then be left out: the reply goes to its chat)."
            ),
            destructive=True,
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={
                "to": {**_TO, "required": False},
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "The message text.",
                    "example": "Running 10 minutes late, see you at 7.",
                },
                "reply_to": _REPLY_TO,
            },
            display_param="text",
        ),
        client_op(
            "send_messenger_file",
            "send_file",
            description=(
                "Send a file from this computer: photos, videos and audio show "
                "inline, anything else as a document (up to 95 MB)."
            ),
            destructive=True,
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={
                "to": {**_TO, "required": False},
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "Path of the file to send.",
                    "example": "C:/Users/me/Pictures/menu.jpg",
                },
                "caption": {
                    "type": "string",
                    "required": False,
                    "description": "Optional text sent with the file.",
                    "example": "Tonight's menu",
                },
                "reply_to": _REPLY_TO,
            },
            display_param="file_path",
        ),
        client_op(
            "forward_messenger_message",
            "forward_message",
            description=(
                "Forward a message (its text and files) to another person or chat."
            ),
            destructive=True,
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={"message_id": _MESSAGE_ID, "to": _TO},
            display_param="to",
        ),
        client_op(
            "react_to_messenger_message",
            "react",
            description="React to a message with an emoji (a heart if none is given).",
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={
                "message_id": _MESSAGE_ID,
                "reaction": {
                    "type": "string",
                    "required": False,
                    "description": "One emoji.",
                    "example": "\U0001f44d",
                },
            },
            display_param="reaction",
        ),
        client_op(
            "unreact_messenger_message",
            "unreact",
            description="Take back your reaction to a message.",
            parallelizable=False,
            tags=("messenger_messages",),
            input_schema={"message_id": _MESSAGE_ID},
            display_param="message_id",
        ),
        client_op(
            "edit_messenger_message",
            "edit_message",
            description="Change the text of a message you sent.",
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={
                "message_id": _MESSAGE_ID,
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "The new text.",
                    "example": "Running 15 minutes late, see you at 7.",
                },
            },
            display_param="text",
        ),
        client_op(
            "unsend_messenger_message",
            "unsend_message",
            description="Unsend a message you sent, for everyone in the chat.",
            destructive=True,
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={"message_id": _MESSAGE_ID},
            display_param="message_id",
        ),
        client_op(
            "set_messenger_typing",
            "set_typing",
            description="Show or clear the typing indicator in a chat.",
            parallelizable=False,
            tags=("messenger_messages",),
            input_schema={
                "to": _TO,
                "typing": {
                    "type": "boolean",
                    "required": False,
                    "description": "True shows typing; false clears it.",
                    "example": True,
                },
            },
            display_param="to",
        ),
        client_op(
            "mark_messenger_chat_read",
            "mark_read",
            description="Mark a regular chat as read.",
            parallelizable=False,
            tags=("messenger_messages", _EVERYDAY),
            input_schema={"chat": _CHAT},
            display_param="chat",
        ),
        # ── messenger_chats ─────────────────────────────────────────────
        client_op(
            "list_messenger_chats",
            "list_chats",
            description=(
                "Your Messenger chats, most recent first, with unread counts and "
                "the last message."
            ),
            tags=("messenger_chats", _EVERYDAY),
            input_schema={
                "limit": _LIMIT,
                "unread_only": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only chats with unread messages.",
                    "example": False,
                },
            },
            display_param=None,
        ),
        client_op(
            "read_messenger_chat",
            "read_chat",
            description=(
                "Read the recent messages of a chat, oldest first. Encrypted "
                "chats show the messages seen since Messenger was connected."
            ),
            tags=("messenger_chats", _EVERYDAY),
            input_schema={"chat": _CHAT, "limit": _LIMIT},
            display_param="chat",
        ),
        client_op(
            "get_messenger_message",
            "get_message",
            description="One message in full, by id.",
            tags=("messenger_chats", _EVERYDAY),
            input_schema={"message_id": _MESSAGE_ID},
            display_param="message_id",
        ),
        client_op(
            "search_messenger_messages",
            "search_messages",
            description=(
                "Find messages containing some text, in one chat or all of them "
                "(searches the messages seen or read so far)."
            ),
            tags=("messenger_chats", _EVERYDAY),
            input_schema={
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "Words to look for.",
                    "example": "dinner",
                },
                "chat": {**_CHAT, "required": False},
                "limit": _LIMIT,
            },
            display_param="text",
        ),
        client_op(
            "download_messenger_attachment",
            "download_attachment",
            description="Save a photo, video, voice message or file from a message.",
            tags=("messenger_chats", _EVERYDAY),
            input_schema={
                "message_id": _MESSAGE_ID,
                "save_dir": {
                    "type": "string",
                    "required": True,
                    "description": "Folder to save into.",
                    "example": "C:/Users/me/Downloads",
                },
                "index": {
                    "type": "integer",
                    "required": False,
                    "description": "Which attachment, from 0 (the first).",
                    "example": 0,
                },
            },
            display_param="message_id",
        ),
        client_op(
            "list_messenger_message_requests",
            "message_requests",
            description="Message requests from people you are not connected with.",
            tags=("messenger_chats", _EVERYDAY),
            input_schema={},
            display_param=None,
        ),
        # ── messenger_people ────────────────────────────────────────────
        client_op(
            "search_messenger_people",
            "search_people",
            description=(
                "Find people by name: matches in your chats first, then Facebook "
                "search results to choose from."
            ),
            tags=("messenger_people", _EVERYDAY),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Name to look for.",
                    "example": "Ada",
                },
            },
            display_param="name",
        ),
        client_op(
            "get_messenger_person",
            "get_person",
            description="A person's name, username and profile link.",
            tags=("messenger_people", _EVERYDAY),
            input_schema={"person": _PERSON},
            display_param="person",
        ),
        client_op(
            "block_messenger_person",
            "block",
            description="Block a person on Facebook (they can no longer message you).",
            destructive=True,
            parallelizable=False,
            tags=("messenger_people",),
            input_schema={"person": _PERSON},
            display_param="person",
        ),
        client_op(
            "unblock_messenger_person",
            "unblock",
            description="Unblock a person you blocked.",
            parallelizable=False,
            tags=("messenger_people",),
            input_schema={"person": _PERSON},
            display_param="person",
        ),
        # ── messenger_groups ────────────────────────────────────────────
        client_op(
            "get_messenger_group_members",
            "group_members",
            description="Who is in a group chat.",
            tags=("messenger_groups",),
            input_schema={"chat": _CHAT},
            display_param="chat",
        ),
        client_op(
            "rename_messenger_group",
            "rename_group",
            description="Rename a group chat.",
            parallelizable=False,
            tags=("messenger_groups",),
            input_schema={
                "chat": _CHAT,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "The new name.",
                    "example": "Friday dinner",
                },
            },
            display_param="name",
        ),
        client_op(
            "set_messenger_nickname",
            "set_nickname",
            description=(
                "Set someone's nickname in a chat (empty clears it). In a "
                "one-to-one chat, person can be left out."
            ),
            parallelizable=False,
            tags=("messenger_groups",),
            input_schema={
                "chat": _CHAT,
                "person": {**_PERSON, "required": False},
                "nickname": {
                    "type": "string",
                    "required": False,
                    "description": "The nickname; empty clears it.",
                    "example": "Captain",
                },
            },
            display_param="nickname",
        ),
        client_op(
            "set_messenger_chat_emoji",
            "set_chat_emoji",
            description="Change a chat's quick reaction emoji.",
            parallelizable=False,
            tags=("messenger_groups",),
            input_schema={
                "chat": _CHAT,
                "emoji": {
                    "type": "string",
                    "required": True,
                    "description": "One emoji.",
                    "example": "\U0001f525",
                },
            },
            display_param="emoji",
        ),
        client_op(
            "list_messenger_themes",
            "list_themes",
            description="Chat themes available for set_messenger_chat_theme.",
            tags=("messenger_groups",),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "set_messenger_chat_theme",
            "set_chat_theme",
            description="Change a chat's theme, by name or id from list_messenger_themes.",
            parallelizable=False,
            tags=("messenger_groups",),
            input_schema={
                "chat": _CHAT,
                "theme": {
                    "type": "string",
                    "required": True,
                    "description": "Theme name or id.",
                    "example": "Love",
                },
            },
            display_param="theme",
        ),
        client_op(
            "set_messenger_group_admin",
            "set_group_admin",
            description="Make someone a group chat admin, or take admin away.",
            parallelizable=False,
            tags=("messenger_groups",),
            input_schema={
                "chat": _CHAT,
                "person": _PERSON,
                "admin": {
                    "type": "boolean",
                    "required": False,
                    "description": "True makes them admin; false removes it.",
                    "example": True,
                },
            },
            display_param="person",
        ),
        # ── messenger_account ───────────────────────────────────────────
        client_op(
            "get_messenger_status",
            "get_status",
            description=(
                "Whether Messenger is connected, which account, and when the "
                "last message arrived."
            ),
            tags=("messenger_account", _EVERYDAY),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "get_messenger_note",
            "get_note",
            description="Whether you have a Messenger Note (the 24-hour status line) up now.",
            tags=("messenger_account",),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "create_messenger_note",
            "create_note",
            description="Post a Messenger Note, shown to your friends for 24 hours.",
            parallelizable=False,
            tags=("messenger_account",),
            input_schema={
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "The note (short).",
                    "example": "Out of office until Monday",
                },
                "audience": {
                    "type": "string",
                    "required": False,
                    "description": "friends (default), public, or contacts.",
                    "example": "friends",
                },
            },
            display_param="text",
        ),
        client_op(
            "delete_messenger_note",
            "delete_note",
            description="Take down a Messenger Note.",
            destructive=True,
            parallelizable=False,
            tags=("messenger_account",),
            input_schema={
                "note_id": {
                    "type": "string",
                    "required": True,
                    "description": "Note id, from create_messenger_note.",
                    "example": "1234567890",
                },
            },
            display_param="note_id",
        ),
    ]
