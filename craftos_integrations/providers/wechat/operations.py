"""WeChat operations: the agent-facing surface of the iLink bot API.

The iLink bot API has seven endpoints: getupdates (the listener),
sendmessage, getuploadurl, getconfig + sendtyping, notifystart/notifystop
(lifecycle, run by the listener). Every user-facing verb they support is
mirrored here; the local reads exist because WeChat offers no history or
contact API, and the agent still needs to re-read a truncated message,
fetch received media, and know whether a reply path is open.

Sets: ``wechat_messages`` (outbound), ``wechat_chats`` (received messages,
media, contacts, account state). Every operation is also in the ``wechat``
umbrella: the whole surface is small enough to load at once.

Intentionally NOT exposed:
- Voice messages out: iLink expects SILK audio, and no encoder ships here.
- Message edit / recall / reactions: the bot API has no such endpoints.
- Group chats: the API declares direct chats only; the bot identity cannot
  be added to WeChat groups.
- Contacts, Moments, other chats of the user: the bot is a separate
  identity (``…@im.bot``), not the user's WeChat account.
- Real-name "bind someone else's bot" flow: only self-bind is offered (the
  user scans with their own WeChat).
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_TO_USER = {
    "type": "string",
    "required": False,
    "description": (
        "WeChat user id to send to. Omit to message the account owner (the "
        "person who connected WeChat), which is almost always right."
    ),
    "example": "",
}


def build_operations() -> List[Operation]:
    return [
        # ── wechat_messages ─────────────────────────────────────────────
        client_op(
            "send_wechat_message",
            "send_text",
            description=(
                "Send a text message on WeChat (to the account owner unless "
                "to_user_id is given). Markdown renders. Text longer than "
                "4000 characters is sent as several messages; keep replies "
                "compact, WeChat allows only about 10 bot messages per user "
                "message. Returns the message ids."
            ),
            destructive=True,  # outward-facing send
            parallelizable=False,
            tags=("wechat_messages", "wechat"),
            input_schema={
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "Message text.",
                    "example": "Done. The report is in your workspace.",
                },
                "to_user_id": _TO_USER,
            },
            display_param="text",
        ),
        client_op(
            "send_wechat_file",
            "send_file",
            description=(
                "Send a local file on WeChat. Images and videos arrive as "
                "native photos and videos, anything else as a file "
                "attachment (set send_as='file' to always attach). Up to "
                "100 MB. An optional caption is sent as a text message first."
            ),
            destructive=True,  # outward-facing send
            parallelizable=False,
            tags=("wechat_messages", "wechat"),
            input_schema={
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "Absolute path of the local file to send.",
                    "example": "C:/Users/me/report.pdf",
                },
                "caption": {
                    "type": "string",
                    "required": False,
                    "description": "Optional text sent just before the file.",
                    "example": "",
                },
                "send_as": {
                    "type": "string",
                    "required": False,
                    "description": "'auto' (default) or 'file' to send an image or video as a plain attachment.",
                    "example": "auto",
                },
                "to_user_id": _TO_USER,
            },
            display_param="file_path",
        ),
        client_op(
            "set_wechat_typing",
            "set_typing",
            description=(
                "Show or clear the 'typing…' indicator in the WeChat chat. "
                "Use it before long work so the user sees the agent is busy."
            ),
            parallelizable=False,
            tags=("wechat_messages", "wechat"),
            input_schema={
                "typing": {
                    "type": "boolean",
                    "required": False,
                    "description": "true to show typing (default), false to clear it.",
                    "example": True,
                },
                "to_user_id": _TO_USER,
            },
            display_param="typing",
        ),
        # ── wechat_chats ────────────────────────────────────────────────
        client_op(
            "download_wechat_media",
            "download_media",
            description=(
                "Download a photo, voice note, video, or file someone sent on "
                "WeChat, decrypted, into a local folder. media_id comes from "
                "the [Attachment …] line of the incoming message. Returns the "
                "saved path."
            ),
            tags=("wechat_chats", "wechat"),
            input_schema={
                "media_id": {
                    "type": "string",
                    "required": True,
                    "description": "Media id from the incoming message's attachment line.",
                    "example": "7448239188117020833:0",
                },
                "save_dir": {
                    "type": "string",
                    "required": True,
                    "description": "Folder to save into (created if missing), e.g. your workspace folder.",
                    "example": "C:/Users/me/workspace/wechat",
                },
            },
            display_param="media_id",
        ),
        client_op(
            "list_wechat_messages",
            "list_messages",
            description=(
                "List recent WeChat messages, received and sent, newest first "
                "(since CraftBot started; WeChat has no history API). Texts "
                "are shortened to 500 characters; use get_wechat_message for "
                "one in full."
            ),
            tags=("wechat_chats", "wechat"),
            input_schema={
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "How many messages (default 20, max 200).",
                    "example": 20,
                },
                "user_id": {
                    "type": "string",
                    "required": False,
                    "description": "Only messages with this WeChat user id.",
                    "example": "",
                },
            },
            display_param="user_id",
        ),
        client_op(
            "get_wechat_message",
            "get_message",
            description=(
                "Read one WeChat message in full by its message id, including "
                "its attachments. Use it when an incoming message is marked "
                "truncated."
            ),
            tags=("wechat_chats", "wechat"),
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Message id from the incoming message.",
                    "example": "7448239188117020833",
                },
            },
            display_param="message_id",
        ),
        client_op(
            "list_wechat_contacts",
            "list_contacts",
            description=(
                "List the WeChat users this bot has talked with: user id, "
                "whether it is the owner, whether a reply context is open, "
                "and hours since their last message."
            ),
            tags=("wechat_chats", "wechat"),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "get_wechat_account_info",
            "get_account_info",
            description=(
                "Get the connected WeChat bot: bot id, owner user id, whether "
                "the session is active or expired, and how long since the "
                "owner last wrote (WeChat stops delivering bot messages about "
                "24 hours after the user's last message)."
            ),
            tags=("wechat_chats", "wechat"),
            input_schema={},
            display_param=None,
        ),
    ]
