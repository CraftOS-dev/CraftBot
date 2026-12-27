"""Forks a chat: a new session that starts as a copy of another one.

The copy holds the conversation up to one agent message (or all of it): the
messages and steps the chat shows, the context the agent works with, and the
files of the session's folder. From there the two sessions are independent.

Paths need care: messages and events name files in the folder of the session
they came from (``.../sessions/<id>/...``). In the copy they name the copied
files, so the fork never changes the original's.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Optional

from agent_core.core.event_stream.event import Event, EventRecord, EventType

if TYPE_CHECKING:
    from app.usage.chat_storage import StoredChatMessage

# Not taken along: events the original session still hands to memory.
_NOT_COPIED = ("EVENT_UNPROCESSED.md",)

_NOTICE = (
    "This chat is a fork: a copy of another chat up to this point. The files "
    "of that chat were copied into this session's folder, and the paths above "
    "name the copies. Background tasks started above belong to the other chat."
)


def path_rewriter(source_id: str, target_id: str) -> Callable[[str], str]:
    """Makes text (JSON included) name the target session's folder where it
    names the source's."""
    pattern = re.compile(r"(sessions(?:/|\\+))" + re.escape(source_id) + r"(?![\w-])")
    return lambda text: pattern.sub(lambda m: m.group(1) + target_id, text)


def records_up_to(
    records: List[EventRecord], until: float
) -> Optional[List[EventRecord]]:
    """The records up to the agent message the chat showed at ``until``, with
    the results of the actions started before it. None when that message is
    no longer in ``records`` (folded into the summary)."""
    last = None
    for index, record in enumerate(records):
        if record.ts.timestamp() > until:
            break
        if record.event.event_type is EventType.AGENT_MESSAGE:
            last = index
    if last is None:
        return None
    kept = records[: last + 1]
    started = {
        record.event.action_id
        for record in kept
        if record.event.event_type is EventType.ACTION_START
    }
    for record in records[last + 1 :]:
        kind = record.event.event_type
        if kind in (EventType.USER_MESSAGE, EventType.AGENT_MESSAGE):
            break
        if kind is EventType.ACTION_END and record.event.action_id in started:
            kept.append(record)
    return kept


def records_from_messages(messages: List["StoredChatMessage"]) -> List[EventRecord]:
    """The conversation as the chat shows it, for a point whose events were
    folded: the summary that replaced them also tells what came later."""
    kinds = {
        "user": ("user message", EventType.USER_MESSAGE),
        "agent": ("agent message", EventType.AGENT_MESSAGE),
    }
    records = []
    for message in messages:
        if message.style not in kinds:
            continue
        kind, event_type = kinds[message.style]
        text = message.content
        for attachment in message.attachments or []:
            text += f"\n[Attachment: {attachment.get('path', '')}]"
        ts = datetime.fromtimestamp(message.timestamp, timezone.utc)
        records.append(
            EventRecord(
                event=Event(
                    message=text,
                    kind=kind,
                    severity="INFO",
                    display_message=message.content,
                    ts=ts,
                    event_type=event_type,
                ),
                ts=ts,
            )
        )
    return records


def copy_records(
    records: List[EventRecord], rewrite: Callable[[str], str]
) -> List[EventRecord]:
    """Independent copies, with the fork's notice at the end."""
    copies = [
        EventRecord.from_dict(
            json.loads(rewrite(json.dumps(record.to_dict(), default=str)))
        )
        for record in records
    ]
    copies.append(
        EventRecord(
            event=Event(
                message=_NOTICE,
                kind="fork",
                severity="INFO",
                event_type=EventType.INTERNAL,
            )
        )
    )
    return copies


def copy_workspace(source: Optional[str], target: Optional[str]) -> None:
    """Copy a session's folder. A file that cannot be read is left out."""
    if not source or not target or not Path(source).is_dir():
        return
    try:
        shutil.copytree(
            source,
            target,
            dirs_exist_ok=True,
            symlinks=True,
            ignore=shutil.ignore_patterns(*_NOT_COPIED),
        )
    except shutil.Error as exc:
        from app.logger import logger

        logger.warning(f"[FORK] {len(exc.args[0])} file(s) not copied from {source}")


def fork_title(title: str) -> str:
    """The fork's name: a placeholder stays one, so the fork gets its own
    title from its first request."""
    from app.i18n import tui

    if title in ("", "New chat", "Main"):
        return "New chat"
    return tui("session_fork_title", title=title)


def copy_history(
    source_id: str,
    target_id: str,
    until: Optional[float],
    folders: "tuple[Optional[str], Optional[str]]",
) -> List[Any]:
    """Copy what is stored of a session (blocking: call it in a thread).
    Returns the copied messages."""
    from app.usage.action_storage import get_action_storage
    from app.usage.chat_storage import get_chat_storage

    rewrite = path_rewriter(source_id, target_id)
    copy_workspace(*folders)
    get_action_storage().copy_session(source_id, target_id, until, rewrite)
    return get_chat_storage().copy_session(source_id, target_id, until, rewrite)
