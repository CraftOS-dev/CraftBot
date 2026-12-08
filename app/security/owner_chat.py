"""The chat app the owner is writing from (Telegram, WhatsApp, Discord).

When the owner messages CraftBot from a private chat in a chat app (not a
group or a server channel, where others would see it), the run knows that
chat from its trusted origin (the trigger, never an action's inputs). Two
things follow from it:

- The agent's text reply to that chat, or to the owner directly, needs no
  approval: it answers the owner and reaches nobody else. A text-message
  action declares which input names the recipient (``recipient_param``);
  files, forwards and messages to anyone else still need approval.
- With Auto mode off, an action that needs approval is asked in that same
  chat (Hermes' gateway approvals, OpenClaw's approval forwarding). The
  owner answers with 1, 2 or 3. Only the owner's own messages in that chat
  count (app/agent_base.py calls ApprovalBroker.answer_from_chat), the card
  shows in the CraftBot window as well, and the first answer wins.
"""

from __future__ import annotations

import asyncio
import json
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from agent_core.utils.logger import logger

# Recipient names the WhatsApp and Telegram personal-account clients resolve
# to the owner's own chat (their _OWNER_ALIASES).
OWNER_ALIASES = frozenset({"user", "owner", "me", "self"})

# The owner's answers to an approval asked in their chat.
ANSWERS = {"1": "allow_once", "2": "allow_session", "3": "deny"}

# A chat message stays readable on a phone and under every platform's limit
# (Discord's, the lowest, is 2000 characters).
_VALUE_CHARS = 600
_MESSAGE_CHARS = 1900

_LANGUAGES = ("en", "es", "id", "ja", "ko")


@dataclass(frozen=True)
class OwnerChat:
    """Where the owner wrote from: the chat a reply or an approval goes to."""

    integration: str  # integration id, e.g. "telegram_bot"
    account: str  # the receiving account, "" when there is only one
    channel_id: str  # the chat
    contact_id: str  # the owner on that platform
    platform: str  # display name, e.g. "Telegram"
    # The owner wrote in their own chat (WhatsApp "message yourself",
    # Telegram Saved Messages), which the owner aliases name.
    self_chat: bool

    def is_chat(self, integration: str, account: str, channel_id: str) -> bool:
        return (
            integration == self.integration
            and channel_id == self.channel_id
            and (not self.account or not account or account == self.account)
        )


def from_origin(origin: Dict[str, Any], platform: str) -> Optional[OwnerChat]:
    integration = str(origin.get("integration_type") or "")
    channel_id = str(origin.get("channel_id") or "")
    if not integration or not channel_id:
        return None
    return OwnerChat(
        integration=integration,
        account=str(origin.get("account") or ""),
        channel_id=channel_id,
        contact_id=str(origin.get("contact_id") or ""),
        platform=platform,
        self_chat=origin.get("is_self_message") is True,
    )


def is_reply(action: Any, inputs: Dict[str, Any], chat: OwnerChat) -> bool:
    """Whether this action sends a text message to the owner's chat."""
    param = getattr(action, "recipient_param", None)
    if not param or getattr(action, "integration", None) != chat.integration:
        return False
    recipient = inputs.get(param)
    if isinstance(recipient, bool) or not isinstance(recipient, (str, int)):
        return False
    recipient = str(recipient).strip()
    account = inputs.get("account")
    if account and chat.account and str(account).strip() != chat.account:
        return False
    if recipient and recipient in (chat.channel_id, chat.contact_id):
        return True
    return chat.self_chat and recipient.lower() in OWNER_ALIASES


def parse_answer(text: str) -> Optional[str]:
    """The decision a chat message gives, or None if it is not an answer."""
    return ANSWERS.get(unicodedata.normalize("NFKC", text or "").strip())


# ── the message ──


def _language() -> str:
    try:
        from app.config import get_ui_language

        code = str(get_ui_language() or "en")
    except Exception:
        code = "en"
    code = code.replace("_", "-").lower()
    if code.startswith("zh"):
        traditional = any(tag in code for tag in ("tw", "hk", "mo", "hant"))
        return "zh-TW" if traditional else "zh-CN"
    base = code.split("-")[0]
    return base if base in _LANGUAGES else "en"


@lru_cache(maxsize=1)
def _catalog() -> Dict[str, Dict[str, Any]]:
    path = Path(__file__).with_name("chat_approval_text.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _fill(template: str, **values: Any) -> str:
    for name, value in values.items():
        template = template.replace("{{" + name + "}}", str(value))
    return template


def _value(value: Any, see_window: str) -> str:
    """An input as the chat shows it. The message goes through the chat
    app's servers, so secret-shaped text and CraftBot's own key values are
    masked first (before cutting, so a cut never leaves part of a key), and
    a long value is cut with a pointer to the window that shows all of it.
    If masking fails, the value is left out."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    try:
        from app.security.output_redact import redact_secrets
        from app.security.redact import redactor

        text = redactor(redact_secrets(text))
    except Exception:
        return see_window
    return text if len(text) <= _VALUE_CHARS else f"{text[:_VALUE_CHARS]}… {see_window}"


def approval_text(request: Any, now: Optional[float] = None) -> str:
    """The approval as a chat message, in the interface language."""
    s = _catalog()[_language()]
    lines = [_fill(s["title"], action=request.action_display_name or request.action_name)]
    if request.reason == "risky_command":
        lines.append(_fill(s["risky"], detail=request.reason_detail))
    elif request.reason == "untrusted_content":
        lines.append(
            _fill(s["untrusted"], detail=request.reason_detail)
            if request.reason_detail
            else s["untrustedNoDetail"]
        )
    else:
        effects = [s["effects"][e] for e in request.effects if e in s["effects"]]
        if effects:
            lines.append(_fill(s["highRisk"], effects=", ".join(effects)))
    # Inputs were shortened and their hidden characters shown when the
    # request was made (approvals._preview), as on the card.
    if request.inputs:
        lines.append("")
        lines.extend(
            f"{key}: {_value(value, s['seeWindow'])}" for key, value in request.inputs.items()
        )
    # The time left: a request that waited its turn in the chat has less.
    now = time.time() if now is None else now
    seconds = max(1, round(request.expires_at - now))
    duration = (
        _fill(s["minutes"], count=round(seconds / 60))
        if seconds >= 60
        else _fill(s["seconds"], count=seconds)
    )
    answers = "\n".join(
        [
            "",
            s["replyWith"],
            f"1 · {s['allowOnce']}",
            f"2 · {s['allowSession']}",
            f"3 · {s['deny']}",
            _fill(s["timeout"], time=duration),
        ]
    )
    text = "\n".join(lines)
    room = _MESSAGE_CHARS - len(answers) - 2
    if len(text) > room:
        text = text[:room] + "…"
    return f"{text}\n{answers}"


# ── sending ──


async def send(chat: OwnerChat, text: str) -> bool:
    """Send a message to the owner's chat through the account it came in on."""
    from app.data.action.integrations._helpers import _shape_result, system_for

    system = system_for(chat.integration)
    if system is None:
        return False
    identity = system.resolve(chat.integration, chat.account or None)
    client = system.client_for(chat.integration, identity)
    raw = client.send_message(chat.channel_id, text)
    if asyncio.iscoroutine(raw):
        raw = await raw
    result = _shape_result(raw, unwrap_envelope=False, success_message=None, fail_message="")
    return result.get("status") != "error"


async def tell(chat: OwnerChat, outcome: str) -> None:
    """Tell the owner's chat how an approval ended (or that it already had)."""
    text = _catalog()[_language()]["outcome"].get(outcome)
    if not text:
        return
    try:
        await send(chat, text)
    except Exception as exc:
        logger.warning(f"[SECURITY] Could not tell {chat.platform} how an approval ended: {exc}")


async def ask(chat: OwnerChat, request: Any) -> bool:
    """Ask the owner for an approval in their chat. False if it was not sent."""
    try:
        sent = await send(chat, approval_text(request))
    except Exception as exc:
        logger.warning(f"[SECURITY] Could not ask for approval on {chat.platform}: {exc}")
        return False
    if not sent:
        logger.warning(f"[SECURITY] Could not ask for approval on {chat.platform}")
    return sent
