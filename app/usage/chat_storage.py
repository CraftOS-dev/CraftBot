# -*- coding: utf-8 -*-
"""
app.usage.chat_storage

SQLite-based storage for chat messages, keyed by session.
Provides local persistence for every session's chat history across restarts.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from agent_core.core.session import MAIN_SESSION_ID

if TYPE_CHECKING:
    from app.session.fork import Cut

try:
    from app.logger import logger
except Exception:
    logger = logging.getLogger(__name__)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


# <session key>/<artifact id>/<content hash>.<extension> (store_ui_images).
_UI_IMAGE_PATH = re.compile(
    r"[0-9a-f]{16}/[A-Za-z0-9_-]{1,80}/[0-9a-f]{16}\.(?:png|jpg|gif|webp)"
)


def _ui_session_key(session_id: str) -> str:
    """A session's images folder: any session id, as a fixed safe name."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


_ROW_COLUMNS = (
    "message_id, sender, content, style, timestamp, attachments, "
    "session_id, options, option_selected, continue_work, "
    "questions, question_response, details, ui_artifact, reference_snapshots, card_id"
)

# A message names its card; the card itself is one record, whichever chats
# show it (app/chat_cards.py). Reads take the record in place of the name.
_CARD = "(SELECT card FROM chat_cards WHERE chat_cards.id = chat_messages.card_id)"
_READ_COLUMNS = _ROW_COLUMNS.replace("card_id", _CARD)
# What a message says, its card in words included.
_SAID = (
    "(content || COALESCE(char(10) || "
    "json_extract(" + _CARD + ", '$.text'), ''))"
)


@dataclass
class StoredChatMessage:
    """A chat message stored in the database."""

    message_id: str
    sender: str
    content: str
    style: str
    timestamp: float
    attachments: Optional[List[Dict[str, Any]]] = None
    session_id: str = MAIN_SESSION_ID
    options: Optional[List[Dict[str, Any]]] = None
    option_selected: Optional[str] = None
    # Mid-run agent progress update (send_message continue_work=true) — the
    # run kept going after this bubble. Persisted so a reload/reconnect
    # doesn't misread the bubble as a run-ending reply.
    continue_work: bool = False
    # The set of questions the message asks (send_message's questions) and
    # what the user did with it (app.chat_questions). A set is open while
    # question_response is empty, so open sets survive a reload as they are.
    questions: Optional[List[Dict[str, Any]]] = None
    question_response: Optional[Dict[str, Any]] = None
    # Expandable payload behind a disclosure (e.g. the raw body of an
    # incoming integration message on the "📩 Incoming …" system stub).
    details: Optional[str] = None
    ui_artifact: Optional[Dict[str, Any]] = None
    references: Optional[List[Dict[str, Any]]] = None
    # The card under the message (app/chat_cards.py), with its state.
    card: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        result = {
            "messageId": self.message_id,
            "sender": self.sender,
            "content": self.content,
            "style": self.style,
            "timestamp": self.timestamp,
            "sessionId": self.session_id,
        }
        if self.references:
            result["references"] = self.references
        if self.attachments:
            result["attachments"] = self.attachments
        if self.options:
            result["options"] = self.options
        if self.option_selected:
            result["optionSelected"] = self.option_selected
        if self.continue_work:
            result["continueWork"] = True
        if self.questions:
            result["questions"] = self.questions
        if self.question_response:
            result["questionResponse"] = self.question_response
        if self.details:
            result["details"] = self.details
        if self.ui_artifact:
            result["uiArtifact"] = self.ui_artifact
        if self.card:
            result["card"] = self.card
        return result


def _row_to_message(row) -> StoredChatMessage:
    return StoredChatMessage(
        message_id=row[0],
        sender=row[1],
        content=row[2],
        style=row[3],
        timestamp=row[4],
        attachments=json.loads(row[5]) if row[5] else None,
        session_id=row[6] or MAIN_SESSION_ID,
        options=json.loads(row[7]) if row[7] else None,
        option_selected=row[8],
        continue_work=bool(row[9]),
        questions=json.loads(row[10]) if row[10] else None,
        question_response=json.loads(row[11]) if row[11] else None,
        details=row[12],
        ui_artifact=json.loads(row[13]) if row[13] else None,
        references=json.loads(row[14]) if row[14] else None,
        card=json.loads(row[15]) if row[15] else None,
    )


class ChatStorage:
    """
    SQLite-based storage for chat messages.

    Every message belongs to a session; reads are session-scoped.
    Messages are stored in a SQLite database in app/data/.usage.
    """

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize chat storage.

        Args:
            db_path: Path to the SQLite database file.
                     If None, uses default location in app/data/.usage.
        """
        if db_path is None:
            from app.config import APP_DATA_PATH

            usage_dir = Path(APP_DATA_PATH) / ".usage"
            usage_dir.mkdir(parents=True, exist_ok=True)
            db_path = str(usage_dir / "chat.db")

        self._db_path = db_path
        # Generative UI outputs' images belong to the chat history: they live
        # beside it and go with the messages that show them.
        self._ui_images_dir = Path(db_path).parent / "generative_ui"
        self._init_db()
        logger.info(f"[ChatStorage] Initialized at {self._db_path}")

    def _init_db(self) -> None:
        """Initialize the database schema."""
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL UNIQUE,
                    sender TEXT NOT NULL,
                    content TEXT NOT NULL,
                    style TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    attachments TEXT,
                    session_id TEXT NOT NULL DEFAULT 'main',
                    options TEXT,
                    option_selected TEXT,
                    continue_work INTEGER NOT NULL DEFAULT 0,
                    details TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Create indexes for common queries
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_chat_timestamp
                ON chat_messages(timestamp)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_chat_message_id
                ON chat_messages(message_id)
            """)

            # Migration from the pre-session schema: rename task_session_id →
            # session_id and map untagged rows to the main session.
            cursor.execute("PRAGMA table_info(chat_messages)")
            columns = [col[1] for col in cursor.fetchall()]
            if "session_id" not in columns:
                cursor.execute(
                    "ALTER TABLE chat_messages ADD COLUMN session_id TEXT NOT NULL DEFAULT 'main'"
                )
                if "task_session_id" in columns:
                    cursor.execute(
                        "UPDATE chat_messages SET session_id = COALESCE(task_session_id, 'main')"
                    )
                logger.info("[ChatStorage] Migrated: added session_id column")
            if "options" not in columns:
                cursor.execute("ALTER TABLE chat_messages ADD COLUMN options TEXT")
            if "option_selected" not in columns:
                cursor.execute(
                    "ALTER TABLE chat_messages ADD COLUMN option_selected TEXT"
                )
            if "continue_work" not in columns:
                cursor.execute(
                    "ALTER TABLE chat_messages ADD COLUMN continue_work "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            if "questions" not in columns:
                cursor.execute("ALTER TABLE chat_messages ADD COLUMN questions TEXT")
            if "question_response" not in columns:
                cursor.execute(
                    "ALTER TABLE chat_messages ADD COLUMN question_response TEXT"
                )
            if "details" not in columns:
                cursor.execute("ALTER TABLE chat_messages ADD COLUMN details TEXT")
            if "reference_snapshots" not in columns:
                cursor.execute(
                    "ALTER TABLE chat_messages ADD COLUMN reference_snapshots TEXT"
                )
            if "ui_artifact" not in columns:
                cursor.execute("ALTER TABLE chat_messages ADD COLUMN ui_artifact TEXT")
            if "card_id" not in columns:
                cursor.execute("ALTER TABLE chat_messages ADD COLUMN card_id TEXT")
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS chat_cards "
                "(id TEXT PRIMARY KEY, card TEXT NOT NULL)"
            )

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_chat_session
                ON chat_messages(session_id, timestamp)
            """)

            # Read receipts must outlive a browser process crash. Keep them
            # beside the messages rather than relying on browser disk flushes.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS chat_session_reads (
                    session_id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    message_timestamp REAL NOT NULL,
                    message_row_id INTEGER NOT NULL
                )
            """)

            conn.commit()

    def get_last_seen_message_ids(self) -> Dict[str, str]:
        """Durable read markers for this single-user CraftBot instance."""
        with sqlite3.connect(self._db_path) as conn:
            return dict(
                conn.execute("""
                SELECT r.session_id, r.message_id FROM chat_session_reads r
                JOIN chat_messages m ON m.message_id = r.message_id
                    AND m.session_id = r.session_id
            """)
            )

    def mark_session_seen(self, session_id: str, message_id: str) -> Optional[str]:
        """Commit a read receipt, ignoring unknown IDs and older receipts.

        Return the committed marker so delayed requests from another window
        cannot move the browser's read position backwards.
        """
        with sqlite3.connect(self._db_path) as conn:
            message = conn.execute(
                "SELECT timestamp, id FROM chat_messages "
                "WHERE session_id = ? AND message_id = ?",
                (session_id, message_id),
            ).fetchone()
            if message is None:
                return None
            conn.execute(
                """
                INSERT INTO chat_session_reads
                    (session_id, message_id, message_timestamp, message_row_id)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    message_id = excluded.message_id,
                    message_timestamp = excluded.message_timestamp,
                    message_row_id = excluded.message_row_id
                WHERE excluded.message_timestamp > chat_session_reads.message_timestamp
                   OR (excluded.message_timestamp = chat_session_reads.message_timestamp
                       AND excluded.message_row_id > chat_session_reads.message_row_id)
            """,
                (session_id, message_id, *message),
            )
            seen = conn.execute(
                "SELECT message_id FROM chat_session_reads WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            conn.commit()
            return seen

    def insert_message(self, message: StoredChatMessage) -> int:
        """
        Insert a single chat message.

        Args:
            message: The StoredChatMessage to insert.

        Returns:
            The row ID of the inserted message.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO chat_messages
                (message_id, sender, content, style, timestamp, attachments, session_id, options, option_selected, continue_work, questions, question_response, details, ui_artifact, reference_snapshots, card_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    message.message_id,
                    message.sender,
                    message.content,
                    message.style,
                    message.timestamp,
                    json.dumps(message.attachments) if message.attachments else None,
                    message.session_id or MAIN_SESSION_ID,
                    json.dumps(message.options) if message.options else None,
                    message.option_selected,
                    1 if message.continue_work else 0,
                    json.dumps(message.questions) if message.questions else None,
                    (
                        json.dumps(message.question_response)
                        if message.question_response
                        else None
                    ),
                    message.details,
                    json.dumps(message.ui_artifact) if message.ui_artifact else None,
                    json.dumps(message.references) if message.references else None,
                    message.card["id"] if message.card else None,
                ),
            )
            row_id = cursor.lastrowid
            if message.card:
                # A card that is already stored keeps what became of it.
                cursor.execute(
                    "INSERT OR IGNORE INTO chat_cards (id, card) VALUES (?, ?)",
                    (message.card["id"], json.dumps(message.card)),
                )
            conn.commit()
            return row_id

    def copy_session(
        self,
        source_id: str,
        target_id: str,
        cut: Optional["Cut"],
        rewrite: Callable[[str], str],
    ) -> List[StoredChatMessage]:
        """Copy a session's messages, before ``cut`` (None: all), with the
        images they show. ``rewrite`` is applied to everything they say about
        files. Returns the copies, oldest first."""
        source_key, target_key = _ui_session_key(source_id), _ui_session_key(target_id)
        images = self._ui_images_dir / source_key
        if images.is_dir():
            shutil.copytree(
                images, self._ui_images_dir / target_key, dirs_exist_ok=True
            )
        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute(
                f"SELECT {_ROW_COLUMNS} FROM chat_messages "
                "WHERE session_id = ? AND timestamp < ? "
                "AND (style != 'user' OR timestamp < ?) ORDER BY timestamp, id",
                (
                    source_id,
                    cut.read_at if cut else float("inf"),
                    cut.said_at if cut else float("inf"),
                ),
            ).fetchall()
            copies = []
            for row in rows:
                message_id, sender, content, style, timestamp, *rest = row
                copies.append(
                    (
                        uuid.uuid4().hex,
                        sender,
                        rewrite(content),
                        style,
                        timestamp,
                        *(
                            rewrite(value).replace(source_key, target_key)
                            if isinstance(value, str)
                            else value
                            for value in rest
                        ),
                    )
                )
            session_column = _ROW_COLUMNS.split(", ").index("session_id")
            copies = [
                (*row[:session_column], target_id, *row[session_column + 1 :])
                for row in copies
            ]
            conn.executemany(
                f"INSERT INTO chat_messages ({_ROW_COLUMNS}) "
                f"VALUES ({', '.join('?' * len(_ROW_COLUMNS.split(', ')))})",
                copies,
            )
            # Read back: a copy shows the same card as the original.
            shown = conn.execute(
                f"SELECT {_READ_COLUMNS} FROM chat_messages "
                "WHERE session_id = ? ORDER BY timestamp, id",
                (target_id,),
            ).fetchall()
        return [_row_to_message(row) for row in shown]

    def get_message_by_id(
        self, session_id: str, message_id: str
    ) -> Optional[StoredChatMessage]:
        """Read an accepted message without crossing session boundaries."""
        with sqlite3.connect(self._db_path) as conn:
            row = conn.execute(
                f"SELECT {_READ_COLUMNS} FROM chat_messages WHERE session_id = ? AND message_id = ?",
                (session_id, message_id),
            ).fetchone()
            return _row_to_message(row) if row else None

    def has_reference(self, session_id: str, kind: str, target_id: str) -> bool:
        """Membership is scoped to persisted messages in the destination."""
        with sqlite3.connect(self._db_path) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM chat_messages m, json_each(m.reference_snapshots) r "
                    "WHERE m.session_id = ? AND json_extract(r.value, '$.kind') = ? "
                    "AND json_extract(r.value, '$.targetId') = ? LIMIT 1",
                    (session_id, kind, target_id),
                ).fetchone()
                is not None
            )

    def reference_page(
        self, session_id: str, cursor: Optional[str], byte_limit: int
    ) -> dict:
        """Page visible history backwards; split long messages without losing text.

        Row IDs are stable acceptance order, including equal timestamps. Cursors
        pin the high-water row and optionally continue a chunk within one message.
        Source clear/delete invalidates them rather than exposing a new history.
        """
        import base64
        from app.references import ReferenceError

        def encode_cursor(high, before, row=0, offset=0):
            return base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "session": session_id,
                        "high": high,
                        "before": before,
                        "row": row,
                        "offset": offset,
                    }
                ).encode()
            ).decode()

        with sqlite3.connect(self._db_path) as conn:
            high = (
                conn.execute(
                    "SELECT MAX(id) FROM chat_messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
                or 0
            )
            before, continued_row, offset = high + 1, 0, 0
            if cursor:
                try:
                    state = json.loads(base64.urlsafe_b64decode(cursor).decode())
                    if state["session"] != session_id:
                        raise ValueError()

                    def cursor_integer(name, default=None):
                        value = state.get(name, default)
                        # SQLite binds signed 64-bit integers. Do not coerce
                        # floats, strings or booleans into cursor positions.
                        if type(value) is not int or not 0 <= value <= (1 << 63) - 1:
                            raise ValueError()
                        return value

                    high, before = cursor_integer("high"), cursor_integer("before")
                    continued_row, offset = (
                        cursor_integer("row", 0),
                        cursor_integer("offset", 0),
                    )
                    if high < 1 or before < 1 or before > high + 1 or offset < 0:
                        raise ValueError()
                    if (offset and not continued_row) or (
                        continued_row
                        and (continued_row != before - 1 or continued_row > high)
                    ):
                        raise ValueError()
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    UnicodeError,
                    OverflowError,
                    AttributeError,
                ) as exc:
                    raise ReferenceError("Invalid reference cursor.") from exc
                if not conn.execute(
                    "SELECT 1 FROM chat_messages WHERE session_id = ? AND id = ?",
                    (session_id, high),
                ).fetchone():
                    raise ReferenceError(
                        "The source history changed; request a fresh page."
                    )
            rows = conn.execute(
                "SELECT id, message_id, sender, timestamp, "
                f"CASE WHEN id = ? THEN substr({_SAID}, ? + 1, ?) ELSE substr({_SAID}, 1, ?) END, length({_SAID}) "
                "FROM chat_messages WHERE session_id = ? AND style IN ('user', 'agent') "
                "AND id <= ? AND id < ? ORDER BY id DESC LIMIT 80",
                (
                    continued_row,
                    offset,
                    byte_limit,
                    byte_limit,
                    session_id,
                    high,
                    before,
                ),
            ).fetchall()
            if continued_row and (
                not rows or rows[0][0] != continued_row or offset >= rows[0][5]
            ):
                raise ReferenceError(
                    "The source message changed; request a fresh page."
                )
            parts, used, last, next_cursor = [], 0, None, None
            for row in rows:
                start = offset if row[0] == continued_row else 0

                def render_chunk(chunk):
                    return json.dumps(
                        {
                            "messageId": row[1],
                            "sender": str(row[2])[:128],
                            "timestamp": row[3],
                            "content": chunk,
                            "offset": start,
                        },
                        ensure_ascii=False,
                    )

                text = render_chunk(row[4])
                remaining = byte_limit - used - (1 if parts else 0)
                if len(text.encode("utf-8")) > remaining:
                    if parts:
                        break
                    low, upper = 0, len(row[4])
                    while low < upper:
                        mid = (low + upper + 1) // 2
                        if len(render_chunk(row[4][:mid]).encode("utf-8")) <= remaining:
                            low = mid
                        else:
                            upper = mid - 1
                    if low == 0 and row[4]:
                        raise ReferenceError(
                            "Too little context is available for this message."
                        )
                    chunk = row[4][:low]
                    text = render_chunk(chunk)
                else:
                    chunk = row[4]
                parts.append(text)
                used += len(text.encode("utf-8")) + (1 if len(parts) > 1 else 0)
                last = row[0]
                if start + len(chunk) < row[5]:
                    next_cursor = encode_cursor(
                        high, row[0] + 1, row[0], start + len(chunk)
                    )
                    break
            more = last is not None and bool(
                conn.execute(
                    "SELECT 1 FROM chat_messages WHERE session_id = ? AND style IN ('user', 'agent') AND id < ? LIMIT 1",
                    (session_id, last),
                ).fetchone()
            )
            if more and not next_cursor:
                next_cursor = encode_cursor(high, last)
            return {
                "text": "\n".join(reversed(parts))
                or "No visible messages in this session.",
                "nextCursor": next_cursor,
                "truncated": bool(next_cursor),
            }

    def close_ui_artifact(self, session_id: str, artifact_id: str) -> int:
        """The user closed a Generative UI output: every stored revision of it
        keeps only a closed marker (``closed_artifact``), its code is dropped.
        Returns how many messages carried it."""
        from app.generative_ui import closed_artifact

        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute(
                "SELECT id, ui_artifact FROM chat_messages "
                "WHERE session_id = ? AND ui_artifact IS NOT NULL "
                "AND json_extract(ui_artifact, '$.id') = ?",
                (session_id, artifact_id),
            ).fetchall()
            for row_id, raw in rows:
                conn.execute(
                    "UPDATE chat_messages SET ui_artifact = ? WHERE id = ?",
                    (json.dumps(closed_artifact(json.loads(raw))), row_id),
                )
            conn.commit()
        self._remove_ui_images(_ui_session_key(session_id), artifact_id)
        return len(rows)

    def store_ui_images(
        self,
        session_id: str,
        artifact_id: str,
        images: Dict[str, Tuple[bytes, str]],
    ) -> Dict[str, str]:
        """Keep an output's images (``read_images``) for its revisions.
        Returns name -> path, as /api/generative-ui serves it."""
        key = _ui_session_key(session_id)
        folder = self._ui_images_dir / key / artifact_id
        stored = {}
        for name, (data, kind) in images.items():
            file = f"{hashlib.sha256(data).hexdigest()[:16]}.{kind}"
            target = folder / file
            if not target.exists():
                folder.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            stored[name] = f"{key}/{artifact_id}/{file}"
        return stored

    def ui_image_file(self, path: str) -> Optional[Path]:
        """The stored image at a path ``store_ui_images`` returned, if any."""
        if not _UI_IMAGE_PATH.fullmatch(path):
            return None
        file = self._ui_images_dir / path
        return file if file.is_file() else None

    def _remove_ui_images(self, *parts: str) -> None:
        """Delete the images of one output, one session, or (no parts) all."""
        folder = self._ui_images_dir.joinpath(*parts)
        if not folder.exists():
            return
        try:
            shutil.rmtree(folder)
        except OSError as exc:
            logger.warning(f"[ChatStorage] Could not delete {folder}: {exc}")

    def get_latest_ui_artifact(
        self, session_id: str, artifact_id: str
    ) -> Optional[dict]:
        """Find a revision even after its event has been folded out of context."""
        with sqlite3.connect(self._db_path) as conn:
            row = conn.execute(
                "SELECT ui_artifact FROM chat_messages "
                "WHERE session_id = ? AND ui_artifact IS NOT NULL "
                "AND json_extract(ui_artifact, '$.id') = ? "
                "ORDER BY json_extract(ui_artifact, '$.revision') DESC LIMIT 1",
                (session_id, artifact_id),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def get_messages(
        self,
        session_id: Optional[str] = None,
        limit: int = 500,
        offset: int = 0,
    ) -> List[StoredChatMessage]:
        """
        Get chat messages ordered by timestamp.

        Args:
            session_id: Restrict to one session (None = all sessions).
            limit: Maximum number of messages to return.
            offset: Number of messages to skip.

        Returns:
            List of StoredChatMessage objects.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            if session_id:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    WHERE session_id = ?
                    ORDER BY timestamp ASC
                    LIMIT ? OFFSET ?
                """,
                    (session_id, limit, offset),
                )
            else:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    ORDER BY timestamp ASC
                    LIMIT ? OFFSET ?
                """,
                    (limit, offset),
                )
            return [_row_to_message(row) for row in cursor.fetchall()]

    def get_recent_messages(
        self, session_id: Optional[str] = None, limit: int = 100
    ) -> List[StoredChatMessage]:
        """
        Get most recent messages for a session.

        Args:
            session_id: Restrict to one session (None = all sessions).
            limit: Maximum number of messages to return.

        Returns:
            List of recent messages ordered by timestamp ascending.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            if session_id:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    WHERE session_id = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """,
                    (session_id, limit),
                )
            else:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    ORDER BY timestamp DESC
                    LIMIT ?
                """,
                    (limit,),
                )
            messages = [_row_to_message(row) for row in cursor.fetchall()]
            # Reverse to get chronological order
            messages.reverse()
            return messages

    def get_latest_messages(self, session_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """The newest message of each session, by session id: {style, content,
        timestamp}, its text cut to a line's worth."""
        latest = {}
        with sqlite3.connect(self._db_path) as conn:
            for session_id in session_ids:
                row = conn.execute(
                    """
                    SELECT style, substr(content, 1, 300), timestamp
                    FROM chat_messages
                    WHERE session_id = ?
                    ORDER BY timestamp DESC, id DESC
                    LIMIT 1
                """,
                    (session_id,),
                ).fetchone()
                if row:
                    latest[session_id] = {
                        "style": row[0],
                        "content": row[1],
                        "timestamp": row[2],
                    }
        return latest

    def clear_messages(self, session_id: Optional[str] = None) -> int:
        """
        Clear messages — one session's, or all when session_id is None.

        Returns:
            Number of messages deleted.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            if session_id:
                cursor.execute(
                    "SELECT COUNT(*) FROM chat_messages WHERE session_id = ?",
                    (session_id,),
                )
                count = cursor.fetchone()[0]
                cursor.execute(
                    "DELETE FROM chat_messages WHERE session_id = ?", (session_id,)
                )
                cursor.execute(
                    "DELETE FROM chat_session_reads WHERE session_id = ?", (session_id,)
                )
            else:
                cursor.execute("SELECT COUNT(*) FROM chat_messages")
                count = cursor.fetchone()[0]
                cursor.execute("DELETE FROM chat_messages")
                cursor.execute("DELETE FROM chat_session_reads")
            # A card goes with the last message that shows it.
            cursor.execute(
                "DELETE FROM chat_cards WHERE id NOT IN "
                "(SELECT card_id FROM chat_messages WHERE card_id IS NOT NULL)"
            )
            conn.commit()
        if session_id:
            self._remove_ui_images(_ui_session_key(session_id))
        else:
            self._remove_ui_images()
        return count

    def get_card(self, session_id: str, card_id: str) -> Optional[Dict[str, Any]]:
        """A card that a message of this session shows, as it is now."""
        with sqlite3.connect(self._db_path) as conn:
            row = conn.execute(
                "SELECT card FROM chat_cards WHERE id = ? AND EXISTS (SELECT 1 "
                "FROM chat_messages WHERE card_id = ? AND session_id = ?)",
                (card_id, card_id, session_id),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def update_card(
        self, card_id: str, status_from: Tuple[str, ...], **state: Any
    ) -> Optional[Dict[str, Any]]:
        """Change a card's state, only while its status is one of
        ``status_from``: of two presses, one runs. Returns the changed card,
        or None when nothing changed."""
        from app.chat_cards import with_text

        with sqlite3.connect(self._db_path, isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT card FROM chat_cards WHERE id = ?", (card_id,)
            ).fetchone()
            card = json.loads(row[0]) if row else None
            if card is None or card["state"]["status"] not in status_from:
                conn.execute("ROLLBACK")
                return None
            card["state"].update(state)
            card = with_text(card)
            conn.execute(
                "UPDATE chat_cards SET card = ? WHERE id = ?",
                (json.dumps(card), card_id),
            )
            conn.execute("COMMIT")
        return card

    def end_interrupted_cards(self, error: str) -> int:
        """At startup nothing runs any more: a card still marked running was
        cut off, and what it did may have happened. Returns how many."""
        with sqlite3.connect(self._db_path) as conn:
            cut_off = conn.execute(
                "SELECT id FROM chat_cards "
                "WHERE json_extract(card, '$.state.status') = 'running'"
            ).fetchall()
        return sum(
            self.update_card(card_id, ("running",), status="unknown", error=error)
            is not None
            for (card_id,) in cut_off
        )

    def get_open_question_sets(
        self, session_id: str
    ) -> List[Tuple[str, List[Dict[str, Any]]]]:
        """
        A session's open question sets as (message_id, questions), oldest
        first: messages asking questions the user has neither answered nor
        closed by writing in the chat input (no question_response yet).
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT message_id, questions FROM chat_messages
                WHERE session_id = ? AND questions IS NOT NULL
                  AND question_response IS NULL
                ORDER BY timestamp ASC
            """,
                (session_id,),
            )
            return [(row[0], json.loads(row[1])) for row in cursor.fetchall()]

    def record_question_response(
        self, message_id: str, response: Dict[str, Any]
    ) -> bool:
        """
        Record what the user did with an open question set. Only the first
        response counts: returns False when the message asks no questions or
        its set already has a response.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE chat_messages SET question_response = ?
                WHERE message_id = ? AND questions IS NOT NULL
                  AND question_response IS NULL
            """,
                (json.dumps(response), message_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def update_option_selected(self, message_id: str, option_value: str) -> bool:
        """
        Mark which option was selected on a message.

        Args:
            message_id: The message ID to update.
            option_value: The value of the selected option.

        Returns:
            True if the message was updated, False if not found.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE chat_messages SET option_selected = ? WHERE message_id = ?",
                (option_value, message_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_message(self, message_id: str) -> bool:
        """
        Delete a message by ID.

        Args:
            message_id: The message ID to delete.

        Returns:
            True if message was deleted, False if not found.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM chat_messages WHERE message_id = ?", (message_id,)
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_messages_before(
        self,
        before_timestamp: float,
        session_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[StoredChatMessage]:
        """
        Get messages older than a given timestamp, ordered newest-first then reversed.

        Args:
            before_timestamp: Unix timestamp upper bound (exclusive).
            session_id: Restrict to one session (None = all sessions).
            limit: Maximum number of messages to return.

        Returns:
            List of messages ordered by timestamp ascending (oldest first).
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            if session_id:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    WHERE timestamp < ? AND session_id = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """,
                    (before_timestamp, session_id, limit),
                )
            else:
                cursor.execute(
                    f"""
                    SELECT {_READ_COLUMNS}
                    FROM chat_messages
                    WHERE timestamp < ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """,
                    (before_timestamp, limit),
                )
            messages = [_row_to_message(row) for row in cursor.fetchall()]
            messages.reverse()  # Return in chronological order
            return messages

    def get_message_count(self, session_id: Optional[str] = None) -> int:
        """Get total number of messages (optionally for one session)."""
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()
            if session_id:
                cursor.execute(
                    "SELECT COUNT(*) FROM chat_messages WHERE session_id = ?",
                    (session_id,),
                )
            else:
                cursor.execute("SELECT COUNT(*) FROM chat_messages")
            return cursor.fetchone()[0]

    def get_stats(self) -> Dict[str, Any]:
        """
        Get storage statistics.

        Returns:
            Dictionary with storage info.
        """
        with sqlite3.connect(self._db_path) as conn:
            cursor = conn.cursor()

            cursor.execute("SELECT COUNT(*) FROM chat_messages")
            total_messages = cursor.fetchone()[0]

            cursor.execute("""
                SELECT MIN(timestamp), MAX(timestamp) FROM chat_messages
            """)
            row = cursor.fetchone()

            return {
                "db_path": self._db_path,
                "total_messages": total_messages,
                "earliest_message": row[0] if row[0] else None,
                "latest_message": row[1] if row[1] else None,
            }


# Global storage instance
_chat_storage: Optional[ChatStorage] = None


def get_chat_storage() -> ChatStorage:
    """Get the global chat storage instance."""
    global _chat_storage
    if _chat_storage is None:
        _chat_storage = ChatStorage()
    return _chat_storage
