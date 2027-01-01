"""Browser interface adapter using WebSocket."""

from __future__ import annotations

import asyncio
import base64
import functools
import gzip
import json
import os
import re
import shutil
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from aiohttp.client_exceptions import ClientConnectionResetError

from agent_core.core.action_framework import action_row_display
from agent_core.core.impl.memory.tuning import (
    PROCESSING_THRESHOLD_DEFAULT,
    SCHEDULE_HOUR_DEFAULT,
    SCHEDULE_MINUTE_DEFAULT,
)
from agent_core.core.models.reasoning import ReasoningChoice
from agent_core.core.session import MAIN_SESSION_ID, SessionType
from agent_core.utils.logger import logger
from app import edition
from app.config import AGENT_FILE_SYSTEM_PATH, AGENT_WORKSPACE_ROOT, APP_DATA_PATH
from app.desktop_mascot import DesktopMascot
from app.i18n import tui
from app.session.project_folder import ProjectFolderError, browse, checked_project
from app.ui_layer.adapters.base import InterfaceAdapter
from app.ui_layer.settings import (
    # General settings
    read_agent_file,
    write_agent_file,
    restore_agent_file,
    reset_agent_state,
    get_general_settings,
    update_general_settings,
    # Proactive mode control
    get_proactive_mode,
    set_proactive_mode,
    # Proactive/scheduler settings
    get_scheduler_config,
    update_scheduler_config,
    toggle_schedule_runtime,
    HEARTBEAT_SCHEDULE_ID,
    DAY_PLANNER_SCHEDULE_ID,
    WEEK_PLANNER_SCHEDULE_ID,
    MONTH_PLANNER_SCHEDULE_ID,
    heartbeat_schedule_expression,
    day_planner_schedule_expression,
    week_planner_schedule_expression,
    month_planner_schedule_expression,
    get_proactive_schedule,
    get_cron_jobs,
    add_cron_job,
    update_cron_job,
    remove_cron_job,
    reset_cron_jobs,
    get_heartbeat_checklist,
    set_heartbeat_checklist,
    reload_proactive_manager,
    # Memory settings
    get_memory_mode,
    set_memory_mode,
    get_memory_items,
    add_memory_item,
    update_memory_item,
    remove_memory_item,
    reset_memory,
    reset_entity_registry,
    clear_unprocessed_events,
    get_memory_stats,
    get_memory_processing_threshold,
    get_memory_processing_threshold_max,
    set_memory_processing_threshold,
    get_unprocessed_event_count,
    memory_schedule_expression,
    set_memory_indexed_files,
    add_memory_indexed_file,
    remove_memory_indexed_file,
    list_indexable_candidates,
    # Model settings
    get_available_providers,
    get_model_settings,
    update_model_settings,
    remove_api_key,
    test_connection,
    validate_can_save,
    get_ollama_models,
    get_provider_models,
    # Subscription OAuth (ChatGPT Plus/Pro, SuperGrok)
    complete_subscription,
    connect_subscription_async,
    disconnect_subscription,
    get_subscription_status,
    prepare_subscription_async,
    setup_subscription,
    # MCP settings
    list_mcp_servers,
    add_mcp_server_from_json,
    remove_mcp_server,
    enable_mcp_server,
    disable_mcp_server,
    update_mcp_server_env,
    save_mcp_server,
    # Skill settings
    list_skills,
    get_skill_info,
    enable_skill,
    disable_skill,
    reload_skills,
    get_skill_search_directories,
    install_skill_from_path,
    install_skill_from_git,
    create_skill_scaffold,
    get_skill_template,
    remove_skill,
)
from app.ui_layer.themes.base import ThemeAdapter, StyleType
from app.ui_layer.themes.theme import BaseTheme
from app.ui_layer.components.protocols import (
    ChatComponentProtocol,
    ActionPanelProtocol,
    StatusBarProtocol,
    FootageComponentProtocol,
)
from app.ui_layer.components.types import (
    ChatMessage,
    ActionItem,
    Attachment,
)
from app.ui_layer.events import UIEvent, UIEventType
from app.ui_layer.commands.executor import CommandExecutor
from app.utils.picture_size import picture_size
from app.ui_layer.onboarding import OnboardingFlowController
from app.ui_layer.diagnostics import LoopStallMonitor
from app.ui_layer.adapters.acp_clients import CLIENT as ACP_CLIENT, AcpClients
from app.ui_layer.adapters.ws_channel import CLIENT_PROTOCOL, ClientChannel
from app.ui_layer.adapters.ws_lanes import message_lane
from app.phone.access import PhoneAccess, PhoneError
from app.phone.relay import DEVICE_HEADER
from app.ui_layer.adapters.ws_auth import WS_PROTOCOL, WsAuth
from app.ui_layer.adapters.session_buffer import (
    SESSION_BUFFER_LIMIT,
    SESSION_BUFFER_SLACK,
    trim_per_session,
)
from contextvars import ContextVar
from app.ui_layer.events.change_detection import ChangeDetection

from app.ui_layer.events.resource_changes import (
    Resource,
    get_notifier as get_resource_notifier,
    notify_resource_changed,
    resource_changes_for_message,
)
from app.agent_app.broadcast import make_todo_broadcast_hook

if TYPE_CHECKING:
    from app.agent_import import AgentImport
    from app.ui_layer.controller.ui_controller import UIController
    from aiohttp import web


# `requestId` of the browser message being handled (task-local). Replies sent
# while handling it echo the id, so the tab that asked can match its reply
# and other tabs can ignore it (plan §A4.5).
_REQUEST_ID: ContextVar[Optional[str]] = ContextVar("ui_request_id", default=None)

# The image types a Generative UI output can show (app.generative_ui.image_kind).
_UI_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _with_request_id(message: Dict[str, Any]) -> Dict[str, Any]:
    """``message`` with the current request's id added to its data, if any."""
    request_id = _REQUEST_ID.get()
    data = message.get("data")
    if request_id is None or not isinstance(data, dict) or "requestId" in data:
        return message
    return {**message, "data": {**data, "requestId": request_id}}


#: The built browser interface.
FRONTEND_DIST = Path(__file__).parent.parent / "browser" / "frontend" / "dist"


# The page's names for the mascot-on-the-desktop settings that differ.
_DESKTOP_MASCOT_KEYS = {"hideInFullScreen": "hide_in_full_screen"}


def _show_craftbot(path: Optional[str]) -> None:
    """Bring the desktop app's window forward (``path`` None: it is already
    going to the page), or open the page in the browser."""
    import subprocess
    import webbrowser

    from app import paths
    from app.instance import read_ui

    if path is None:
        subprocess.Popen(
            [sys.executable, str(paths.CODE_ROOT / "craftbot.py"), "open"],
            cwd=str(paths.CODE_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    ui = read_ui()
    if ui:
        webbrowser.open(ui["url"].rstrip("/") + path)


def _index_response(index_path: Path, backend_port: Optional[int], phone: str = ""):
    """A page, told which backend port this run uses (app/instance.py), or set
    up for a phone (``phone``: its id)."""
    from aiohttp import web

    if backend_port is None:
        return web.FileResponse(index_path)
    from app.instance import inject_runtime_config

    try:
        html = index_path.read_bytes()
    except OSError:
        raise web.HTTPNotFound()
    if phone:
        from app.phone.pages import head_tags

        html = html.replace(b"</head>", head_tags().encode() + b"</head>", 1)
    return web.Response(
        body=inject_runtime_config(html, backend_port, phone),
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-cache"},
    )


def _make_static_or_spa(dist: Path, backend_port: Optional[int] = None):
    """Build the catch-all handler: serve a file from dist/, else index.html.

    Every request path is resolved and must land inside the resolved dist/
    (symlinks included); anything else is a 404, never a file from elsewhere.
    With ``backend_port``, the pages (index.html, and desktop.html for the
    mascot on the desktop) carry that port for the UI to use.
    """
    from aiohttp import web

    dist_root = dist.resolve()
    index_path = dist_root / "index.html"
    pages = (index_path, dist_root / "desktop.html")

    async def _static_or_spa(request: web.Request) -> web.StreamResponse:
        phone = request.headers.get(DEVICE_HEADER, "")
        req_path = request.match_info.get("path", request.path[1:])
        if not req_path:
            return _index_response(index_path, backend_port, phone)
        # Refuse drive/root/UNC paths before touching the filesystem: joining
        # an absolute path replaces dist/ outright, and resolving //host/share
        # makes Windows authenticate to that host.
        if PureWindowsPath(req_path).anchor or PurePosixPath(req_path).anchor:
            raise web.HTTPNotFound()
        try:
            file_path = (dist_root / req_path).resolve()
        except (OSError, ValueError):
            raise web.HTTPNotFound()
        if not file_path.is_relative_to(dist_root):
            raise web.HTTPNotFound()
        if file_path in pages and file_path.is_file():
            return _index_response(file_path, backend_port, phone)
        if file_path.is_file():
            if phone:
                return await _file_for_phone(request, file_path)
            return web.FileResponse(file_path)
        return _index_response(index_path, backend_port, phone)

    return _static_or_spa


def _row_for_windows(row: Dict[str, Any]) -> Dict[str, Any]:
    """An action's row without its input and output: no window shows them, and
    with them the first message to a phone was many megabytes. The to-do list
    of the terminal is read from its action's input."""
    if row.get("itemType") != "action":
        return row
    is_todos = re.sub(r"[\s-]+", "_", row.get("name", "").lower()) == "update_todos"
    left_out = ("output",) if is_todos else ("input", "output")
    return {k: v for k, v in row.items() if k not in left_out}


def _for_windows(message: Dict[str, Any]) -> Dict[str, Any]:
    """A broadcast as the windows get it. Apps connected through ACP show more
    of an action (acp_clients.py)."""
    data = message.get("data")
    if message.get("type") in ("action_add", "action_update"):
        return {**message, "data": _row_for_windows(data)}
    if message.get("type") == "agent_stream" and data.get("actions"):
        actions = [
            {k: v for k, v in action.items() if k != "input"}
            for action in data["actions"]
        ]
        return {**message, "data": {**data, "actions": actions}}
    return message


# Named here: Windows can have another type registered for .js, and a browser
# refuses scripts that come as one.
_COMPRESSED_TYPES = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}


@functools.lru_cache(maxsize=32)
def _gzipped(path: Path, _modified: int) -> bytes:
    return gzip.compress(path.read_bytes(), 6)


async def _file_for_phone(request: "web.Request", path: Path):
    """A file of the interface on its way to a phone: compressed, because it
    leaves this computer over the user's uplink, and kept there when its name
    changes with its content."""
    from aiohttp import web

    headers = {"Vary": "Accept-Encoding"}
    if path.parent.name == "assets":
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    content_type = _COMPRESSED_TYPES.get(path.suffix)
    if content_type is None or (
        "gzip" not in request.headers.get("Accept-Encoding", "")
    ):
        return web.FileResponse(path, headers=headers)
    body = await asyncio.to_thread(_gzipped, path, path.stat().st_mtime_ns)
    return web.Response(
        body=body,
        content_type=content_type,
        headers={**headers, "Content-Encoding": "gzip"},
    )


# What a page from a file may do: run, but as a page of no site, so without
# CraftBot's session, storage or address.
_FILE_POLICY = (
    "sandbox allow-scripts allow-forms allow-modals allow-downloads "
    "allow-popups allow-popups-to-escape-sandbox"
)


async def _without_rights(request: "web.Request", response) -> None:
    """Nothing under /api is a page of CraftBot's own, but a file it gives out
    can be one that somebody else wrote: a web page or a drawing in the
    workspace. Opened by its address, it must not run as CraftBot. A browser's
    PDF viewer keeps to itself, and does not open in a sandbox."""
    if request.path.startswith("/api/") and response.content_type != "application/pdf":
        response.headers.setdefault("Content-Security-Policy", _FILE_POLICY)


# Settings > Security and approval-card messages (security_settings.py).
_SECURITY_MESSAGES = frozenset(
    {
        "security_get",
        "security_set_level",
        "security_update",
        "security_reset",
        "security_approval_response",
        "security_approvals_list",
        "security_check_run",
        "security_check_fix",
    }
)


# Messages that only a person at an interface sends.
_USER_INPUT = frozenset(
    {
        "message",
        "command",
        "option_click",
        "question_response",
        "security_approval_response",
        "session_stop",
    }
)


def _picture_fields(relative_path: str, mime_type: str) -> Dict[str, int]:
    """``width`` and ``height`` for an attachment in the workspace: its pixel
    size when it is a picture, zeros otherwise."""
    width, height = picture_size(Path(AGENT_WORKSPACE_ROOT) / relative_path, mime_type)
    return {"width": width, "height": height}


class BrowserThemeAdapter(ThemeAdapter):
    """Browser-specific theme adapter outputting CSS-compatible styles."""

    def format_text(self, text: str, style_type: StyleType) -> Dict[str, Any]:
        """Format text with CSS styling info."""
        style = self._theme.get_style(style_type)
        return {
            "text": text,
            "style": style.to_css(),
            "styleType": style_type.value,
        }

    def format_chat_message(
        self,
        label: str,
        message: str,
        style_type: StyleType,
    ) -> Dict[str, Any]:
        """Format a chat message for browser."""
        style = self._theme.get_style(style_type)
        return {
            "label": label,
            "message": message,
            "style": style.to_css(),
            "styleType": style_type.value,
        }

    def format_action_item(
        self,
        name: str,
        status: str,
        indent: int = 0,
    ) -> Dict[str, Any]:
        """Format an action panel item for browser."""
        icon = self._theme.get_status_icon(status)
        style_type = self._theme.get_status_style(status)
        style = self._theme.get_style(style_type)

        return {
            "name": name,
            "status": status,
            "icon": icon,
            "indent": indent,
            "style": style.to_css(),
        }

    def get_theme_css(self) -> str:
        """Get CSS variables for the theme."""
        theme = self._theme
        return f"""
:root {{
    --color-primary: {theme.COLOR_PRIMARY};
    --color-white: {theme.COLOR_WHITE};
    --color-gray: {theme.COLOR_GRAY};
    --color-dark-gray: {theme.COLOR_DARK_GRAY};
    --color-black: {theme.COLOR_BLACK};
    --color-red: {theme.COLOR_RED};
    --color-green: {theme.COLOR_GREEN};
    --color-blue: {theme.COLOR_BLUE};
    --color-yellow: {theme.COLOR_YELLOW};
}}
"""


class BrowserChatComponent(ChatComponentProtocol):
    """Browser chat component sending messages via WebSocket."""

    def __init__(self, adapter: "BrowserAdapter") -> None:
        self._adapter = adapter
        self._messages: List[ChatMessage] = []
        self._trim_at = SESSION_BUFFER_LIMIT
        # Chat SQLite calls run off the event loop on ONE worker thread, so
        # they execute in the order they were issued: a history read sees
        # earlier inserts, and an option update never lands before the
        # insert of its message.
        self._db = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ui-chat-db")
        self._storage = None
        self._init_storage()

    def _init_storage(self) -> None:
        """Initialize storage and load persisted messages."""
        try:
            from app.usage.chat_storage import get_chat_storage

            self._storage = get_chat_storage()

            # Load recent messages from storage (initial page)
            stored_messages = self._storage.get_recent_messages(limit=50)
            for stored in stored_messages:
                self._messages.append(self._stored_to_chat_message(stored))
        except Exception:
            # Storage may not be available, continue without persistence
            pass

    @staticmethod
    def _stored_to_chat_message(stored) -> ChatMessage:
        """Rehydrate a StoredChatMessage row into the live ChatMessage shape."""
        from app.ui_layer.components.types import ChatMessageOption

        attachments = None
        if stored.attachments:
            attachments = [
                Attachment(
                    name=att.get("name", ""),
                    path=att.get("path", ""),
                    type=att.get("type", ""),
                    size=att.get("size", 0),
                    url=att.get("url", ""),
                    source=att.get("source", ""),
                    **_picture_fields(att.get("path", ""), att.get("type", "")),
                )
                for att in stored.attachments
            ]
        options = None
        if stored.options:
            options = [
                ChatMessageOption(
                    label=o.get("label", ""),
                    value=o.get("value", ""),
                    style=o.get("style", "default"),
                )
                for o in stored.options
            ]
        return ChatMessage(
            sender=stored.sender,
            content=stored.content,
            style=stored.style,
            timestamp=stored.timestamp,
            message_id=stored.message_id,
            attachments=attachments,
            session_id=stored.session_id,
            options=options,
            option_selected=stored.option_selected,
            continue_work=stored.continue_work,
            questions=stored.questions,
            question_response=stored.question_response,
            details=stored.details,
            ui_artifact=stored.ui_artifact,
            references=stored.references,
        )

    async def append_message(
        self, message: ChatMessage, *, require_persistence: bool = False
    ) -> None:
        """Append message and broadcast to clients."""
        if require_persistence and not self._storage:
            raise RuntimeError("Chat storage is unavailable")
        self._messages.append(message)
        self._trim_buffer()

        # Persist to storage
        if self._storage:
            try:
                from app.usage.chat_storage import StoredChatMessage

                attachments_data = None
                if message.attachments:
                    attachments_data = [
                        {
                            "name": att.name,
                            "path": att.path,
                            "type": att.type,
                            "size": att.size,
                            "url": att.url,
                            **({"source": att.source} if att.source else {}),
                        }
                        for att in message.attachments
                    ]
                options_data = None
                if message.options:
                    options_data = [
                        {"label": o.label, "value": o.value, "style": o.style}
                        for o in message.options
                    ]
                stored = StoredChatMessage(
                    message_id=message.message_id,
                    sender=message.sender,
                    content=message.content,
                    style=message.style,
                    timestamp=message.timestamp,
                    attachments=attachments_data,
                    session_id=message.session_id,
                    options=options_data,
                    continue_work=message.continue_work,
                    questions=message.questions,
                    question_response=message.question_response,
                    details=message.details,
                    ui_artifact=message.ui_artifact,
                    references=message.references,
                )
                await self.run_storage(self._storage.insert_message, stored)
            except Exception:
                if require_persistence:
                    self._messages.remove(message)
                    raise

        # ChatMessage.to_dict() is the WS wire format (always emits sessionId).
        await self._adapter._broadcast(
            {
                "type": "chat_message",
                "data": message.to_dict(),
            }
        )

    async def clear(self, session_id: Optional[str] = None) -> None:
        """Clear messages (one session's, or all) and notify clients."""
        if session_id:
            self._messages = [m for m in self._messages if m.session_id != session_id]
        else:
            self._messages.clear()

        # Clear from storage
        if self._storage:
            try:
                await self.run_storage(self._storage.clear_messages, session_id)
            except Exception:
                pass

        await self._adapter._broadcast(
            {
                "type": "chat_clear",
                "data": {"sessionId": session_id},
            }
        )

    async def close_ui_artifact(self, session_id: str, artifact_id: str) -> int:
        """The user closed a Generative UI output: loaded and stored messages
        keep only a closed marker for it. Returns how many stored messages
        carried it."""
        from app.generative_ui import closed_artifact

        for message in self._messages:
            artifact = message.ui_artifact
            if (
                message.session_id == session_id
                and artifact
                and artifact.get("id") == artifact_id
            ):
                message.ui_artifact = closed_artifact(artifact)
        if not self._storage:
            return 0
        return await self.run_storage(
            self._storage.close_ui_artifact, session_id, artifact_id
        )

    async def load_session(self, session_id: str) -> List[ChatMessage]:
        """Load the recent messages of a session that was created in storage
        (a fork), as init loads every session's."""
        if not self._storage:
            return []
        stored = await self.run_storage(
            self._storage.get_recent_messages,
            session_id=session_id,
            limit=SESSION_BUFFER_LIMIT,
        )
        messages = [self._stored_to_chat_message(m) for m in stored]
        self._messages.extend(messages)
        return messages

    def drop_session_messages(self, session_id: str) -> None:
        """Drop a session's messages from memory only (storage already cleared
        by the caller — e.g. the /clear command or session_clear handler)."""
        self._messages = [m for m in self._messages if m.session_id != session_id]

    def scroll_to_bottom(self) -> None:
        """No-op - handled by frontend."""
        pass

    def get_messages(self) -> List[ChatMessage]:
        """Get all loaded messages."""
        return self._messages.copy()

    def get_recent_messages(self) -> List[ChatMessage]:
        """Loaded messages capped to the last SESSION_BUFFER_LIMIT per session."""
        return self._capped(self._messages)

    @staticmethod
    def _capped(messages: List[ChatMessage]) -> List[ChatMessage]:
        # Open question sets stay: their cards wait for the user's answers.
        return trim_per_session(
            messages,
            SESSION_BUFFER_LIMIT,
            session_of=lambda m: m.session_id,
            keep=lambda m: bool(m.questions) and not m.question_response,
        )

    def _trim_buffer(self) -> None:
        """Bound the buffer (RS-1.8); older history stays in storage."""
        if len(self._messages) <= self._trim_at:
            return
        self._messages = self._capped(self._messages)
        self._trim_at = len(self._messages) + SESSION_BUFFER_SLACK

    async def run_storage(self, fn, *args, **kwargs):
        """Run a blocking chat-storage call on the ordered storage worker."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._db, functools.partial(fn, *args, **kwargs)
        )

    def get_messages_before(
        self,
        before_timestamp: float,
        session_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[ChatMessage]:
        """Get older messages from storage before a given timestamp."""
        if not self._storage:
            return []
        try:
            stored = self._storage.get_messages_before(
                before_timestamp, session_id=session_id, limit=limit
            )
            return [self._stored_to_chat_message(s) for s in stored]
        except Exception:
            return []

    def get_total_count(self, session_id: Optional[str] = None) -> int:
        """Get total message count from storage."""
        if not self._storage:
            return len(self._messages)
        try:
            return self._storage.get_message_count(session_id)
        except Exception:
            return len(self._messages)


# Row statuses that end an activity row (it gets its completion time).
TERMINAL_ROW_STATUSES = ("completed", "error", "cancelled")


class BrowserActionPanelComponent(ActionPanelProtocol):
    """Browser activity feed component.

    Holds the per-session activity items (actions and reasoning) rendered
    inline in each session's chat. Write-through persisted to ActionStorage
    (like chat messages), so the feed survives restarts and crashes
    independently of the session's event stream, which summarizes and
    prunes itself for LLM context.
    """

    # How many items per session to load back into memory at boot. Bounds
    # the init payload; the full history stays in storage.
    RESTORE_PER_SESSION_LIMIT = 100

    def __init__(self, adapter: "BrowserAdapter") -> None:
        self._adapter = adapter
        self._items: List[ActionItem] = []
        # Background task state that arrived before its row (the registry
        # reports a task at once; its action_start comes with the next pump).
        self._pending_background: Dict[str, Dict[str, Any]] = {}
        self._trim_at = SESSION_BUFFER_LIMIT
        self._storage = None
        self._init_storage()

    def _init_storage(self) -> None:
        """Initialize storage and load each session's recent items."""
        try:
            from app.usage.action_storage import get_action_storage

            self._storage = get_action_storage()

            # Anything still 'running' in storage died with the previous
            # process — close it out before loading.
            self._storage.mark_running_interrupted()

            for stored in self._storage.get_recent_items_by_session(
                self.RESTORE_PER_SESSION_LIMIT
            ):
                self._items.append(self._stored_to_item(stored))
        except Exception:
            # Storage may not be available, continue without persistence
            logger.exception("[ActionStorage] Failed to initialize activity storage")

    @staticmethod
    def _stored_to_item(stored) -> ActionItem:
        return ActionItem(
            id=stored.id,
            name=stored.name,
            status=stored.status,
            item_type=stored.item_type,
            session_id=stored.session_id,
            created_at=stored.created_at,
            completed_at=stored.completed_at,
            input_data=stored.input_data,
            output_data=stored.output_data,
            error_message=stored.error_message,
            description=stored.description,
        )

    async def load_session(self, session_id: str) -> List[ActionItem]:
        """Load the recent items of a session that was created in storage
        (a fork), as the start loads every session's."""
        if not self._storage:
            return []
        stored = await asyncio.to_thread(
            self._storage.get_items, session_id, self.RESTORE_PER_SESSION_LIMIT
        )
        items = [self._stored_to_item(item) for item in stored]
        self._items.extend(items)
        return items

    def _persist_item(self, item: ActionItem) -> None:
        """Write-through an item's full current state to storage (written on
        the storage's writer thread, in order)."""
        if not self._storage:
            return
        try:
            from app.usage.action_storage import StoredActionItem

            self._storage.save_item_later(
                StoredActionItem(
                    id=item.id,
                    name=item.name,
                    status=item.status,
                    item_type=item.item_type,
                    session_id=item.session_id,
                    created_at=item.created_at,
                    completed_at=item.completed_at,
                    input_data=item.input_data,
                    output_data=item.output_data,
                    error_message=item.error_message,
                    description=item.description,
                )
            )
        except Exception as e:
            logger.warning(f"[ActionStorage] Failed to persist item {item.id}: {e}")

    @staticmethod
    def _item_payload(item: ActionItem) -> Dict[str, Any]:
        """Wire payload for an activity item (always carries sessionId).

        An action item also carries its row's line (what the model said the
        call does) and icon (the action's icon or integration, ActionMetadata,
        looked up by name when it is sent, so a stored item shows the same
        way)."""
        payload = {
            "id": item.id,
            "name": item.name,
            "status": item.status,
            "itemType": item.item_type,
            "sessionId": item.session_id,
            "createdAt": int(item.created_at * 1000),
            "completedAt": (
                int(item.completed_at * 1000) if item.completed_at else None
            ),
            "duration": item.duration,
            "input": item.input_data,
            "output": item.output_data,
            "error": item.error_message,
        }
        if item.item_type == "action":
            payload["description"] = item.description
            payload.update(action_row_display(item.name))
        if item.background:
            payload["background"] = item.background
        return payload

    async def add_item(self, item: ActionItem) -> None:
        """Add item, persist it, and broadcast. Prevents duplicates by ID."""
        # Check if item with same ID already exists
        for existing in self._items:
            if existing.id == item.id:
                # Item already exists, just update its status if needed
                if existing.status != item.status:
                    await self.update_item(existing.id, item.status)
                return

        pending = self._pending_background.pop(item.id, None)
        if pending:
            item.background = pending
        self._items.append(item)
        self._trim_buffer()
        self._persist_item(item)

        await self._adapter._broadcast(
            {
                "type": "action_add",
                "data": self._item_payload(item),
            }
        )

    async def _broadcast_update(self, item: ActionItem) -> None:
        """Broadcast an action_update for an item's current state."""
        data = {
            "id": item.id,
            "itemType": item.item_type,
            "status": item.status,
            "sessionId": item.session_id,
            "completedAt": (
                int(item.completed_at * 1000) if item.completed_at else None
            ),
            "duration": item.duration,
            "output": item.output_data,
            "error": item.error_message,
        }
        if item.background:
            data["background"] = item.background
        await self._adapter._broadcast({"type": "action_update", "data": data})

    async def update_item_background(
        self, item_id: str, background: Dict[str, Any]
    ) -> None:
        """Merge a background task's state into its row and broadcast it.
        Kept until the row arrives when it is not there yet."""
        for item in self._items:
            if item.id == item_id:
                item.background = {**(item.background or {}), **background}
                await self._broadcast_update(item)
                return
        self._pending_background[item_id] = {
            **self._pending_background.get(item_id, {}),
            **background,
        }

    async def update_item(self, item_id: str, status: str) -> None:
        """Update item status by ID, persist, and broadcast."""
        for item in self._items:
            if item.id == item_id:
                item.status = status
                # Record completion time for terminal statuses
                if status in TERMINAL_ROW_STATUSES and item.completed_at is None:
                    item.completed_at = time.time()
                self._persist_item(item)
                await self._broadcast_update(item)
                return

    async def update_item_by_name(
        self,
        action_name: str,
        session_id: str,
        status: str,
        action_id: str = "",
        output: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """Update item status by matching name and session."""
        matched_item = None

        # First try exact ID match if provided
        if action_id:
            for item in self._items:
                if item.id == action_id:
                    matched_item = item
                    break

        # Try matching by name + session + running status
        if not matched_item and session_id:
            for item in reversed(self._items):
                if (
                    item.item_type == "action"
                    and item.name == action_name
                    and item.session_id == session_id
                    and item.status == "running"
                ):
                    matched_item = item
                    break

        # Fallback: match by just name + running status
        if not matched_item:
            for item in reversed(self._items):
                if (
                    item.item_type == "action"
                    and item.name == action_name
                    and item.status == "running"
                ):
                    matched_item = item
                    break

        if matched_item:
            matched_item.status = status
            # Record completion time for terminal statuses
            if status in TERMINAL_ROW_STATUSES and matched_item.completed_at is None:
                matched_item.completed_at = time.time()
            # Set output and error data
            if output is not None:
                matched_item.output_data = output
            if error is not None:
                matched_item.error_message = error

            self._persist_item(matched_item)
            await self._broadcast_update(matched_item)

    async def update_item_data(
        self,
        item_id: str,
        output: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """Update an item's output/error data."""
        for item in self._items:
            if item.id == item_id:
                if output is not None:
                    item.output_data = output
                if error is not None:
                    item.error_message = error
                self._persist_item(item)
                await self._broadcast_update(item)
                return

    async def remove_item(self, item_id: str) -> None:
        """Remove item and broadcast."""
        removed = next((i for i in self._items if i.id == item_id), None)
        self._items = [i for i in self._items if i.id != item_id]
        if self._storage:
            try:
                self._storage.delete_item_later(item_id)
            except Exception:
                pass

        await self._adapter._broadcast(
            {
                "type": "action_remove",
                "data": {
                    "id": item_id,
                    "sessionId": removed.session_id if removed else None,
                },
            }
        )

    async def clear(self) -> None:
        """Clear all items (memory + storage) and broadcast."""
        self._items.clear()
        if self._storage:
            try:
                self._storage.clear_items_later()
            except Exception:
                pass

        await self._adapter._broadcast(
            {
                "type": "action_clear",
            }
        )

    def drop_session_items(self, session_id: str) -> None:
        """Drop a session's items from memory only (storage rows are cleared
        by the owner of the operation — session deletion purges them via the
        session-delete hook, conversation clears purge them alongside the
        chat rows)."""
        self._items = [i for i in self._items if i.session_id != session_id]

    def get_items(self) -> List[ActionItem]:
        """Get all loaded items."""
        return self._items.copy()

    def get_recent_items(self) -> List[ActionItem]:
        """Loaded items capped to the last SESSION_BUFFER_LIMIT per session."""
        return self._capped(self._items)

    @staticmethod
    def _capped(items: List[ActionItem]) -> List[ActionItem]:
        # Running items stay: later status updates look them up here.
        return trim_per_session(
            items,
            SESSION_BUFFER_LIMIT,
            session_of=lambda i: i.session_id,
            keep=lambda i: i.status == "running",
        )

    def _trim_buffer(self) -> None:
        """Bound the buffer (RS-1.8); older items stay in storage."""
        if len(self._items) <= self._trim_at:
            return
        self._items = self._capped(self._items)
        self._trim_at = len(self._items) + SESSION_BUFFER_SLACK


class BrowserStatusBarComponent(StatusBarProtocol):
    """Browser status bar component."""

    def __init__(self, adapter: "BrowserAdapter") -> None:
        self._adapter = adapter
        self._status: str = "Agent is idle"
        self._loading: bool = False

    async def set_status(self, message: str) -> None:
        """Set status and broadcast."""
        self._status = message
        await self._adapter._broadcast(
            {
                "type": "status_update",
                "data": {
                    "message": message,
                    "loading": self._loading,
                },
            }
        )

    async def set_loading(self, loading: bool) -> None:
        """Set loading state and broadcast."""
        self._loading = loading
        await self._adapter._broadcast(
            {
                "type": "status_update",
                "data": {
                    "message": self._status,
                    "loading": loading,
                },
            }
        )

    def get_status(self) -> str:
        """Get current status."""
        return self._status


class BrowserFootageComponent(FootageComponentProtocol):
    """Browser footage component."""

    def __init__(self, adapter: "BrowserAdapter") -> None:
        self._adapter = adapter
        self._visible: bool = False

    async def update(self, image_bytes: bytes) -> None:
        """Update footage - send as base64."""
        import base64

        b64 = base64.b64encode(image_bytes).decode("utf-8")
        await self._adapter._broadcast(
            {
                "type": "footage_update",
                "data": {
                    "image": f"data:image/png;base64,{b64}",
                },
            }
        )

    async def clear(self) -> None:
        """Clear footage."""
        await self._adapter._broadcast(
            {
                "type": "footage_clear",
            }
        )

    def set_visible(self, visible: bool) -> None:
        """Set visibility."""
        self._visible = visible
        asyncio.create_task(
            self._adapter._broadcast(
                {
                    "type": "footage_visibility",
                    "data": {"visible": visible},
                }
            )
        )


class BrowserAdapter(InterfaceAdapter):
    """
    Browser interface adapter using WebSocket.

    Provides a web-based interface for CraftBot accessible via browser.
    Communicates with the React frontend via WebSocket.
    """

    def __init__(
        self,
        controller: "UIController",
        host: Optional[str] = None,
        port: int = 7926,
    ) -> None:
        super().__init__(controller, "browser")
        # CRAFTBOT_BIND_HOST (app/instance.py): loopback unless set, e.g. to
        # 0.0.0.0 in Docker. The Host/Origin guard stays loopback-only.
        from app.instance import bind_host

        self._host = host or bind_host()
        self._port = int(os.environ.get("BROWSER_PORT", port))
        # Host services for the Agent Apps CraftBot launches. Set up before the
        # agent restores its apps, so an app started then reaches it too.
        from app.agent_app.integration_bridge import IntegrationBridge

        self._integration_bridge = IntegrationBridge(self._port)
        # Origin allowlist + per-process session token for /ws (ws_auth.py).
        self._ws_auth = WsAuth(self._port)
        self._theme_adapter = BrowserThemeAdapter(BaseTheme())
        self._chat = BrowserChatComponent(self)
        self._action_panel = BrowserActionPanelComponent(self)
        self._status_bar = BrowserStatusBarComponent(self)
        self._footage = BrowserFootageComponent(self)
        self._app: Optional["web.Application"] = None
        self._ws_clients: Set = set()
        # Per-connection outbound queues (ws_channel.py) and message lanes
        # (ws_lanes.py): slow clients and slow requests don't hold up others.
        self._channels: Dict[Any, ClientChannel] = {}
        self._lane_locks: Dict[tuple, asyncio.Lock] = {}
        self._lane_tasks: Set[asyncio.Task] = set()
        # Other apps connected through `craftbot acp`: each gets the frames
        # of its own chats only.
        self._acp = AcpClients(self)
        # One shared read-only query of the framework registry.
        self._framework_app_list_task: Optional[asyncio.Task] = None
        self._framework_app_list_version = 0
        self._framework_lifecycle_pending: Dict[str, dict] = {}
        # Chat browser panels (every session's Mini Browser): their viewers,
        # live views and requests. Constructing it starts nothing (no browser
        # thread, no Chromium).
        try:
            from app.mini_browser.ws import MiniBrowserWS

            self._mini_browser_ws: Optional[Any] = MiniBrowserWS(self)
        except Exception as e:
            self._mini_browser_ws = None
            logger.warning(f"[BROWSER ADAPTER] Mini Browser unavailable: {e}")
        # The user's phones (app/phone), and which of them each connection is.
        self._phone = PhoneAccess(
            self._port,
            changed=self._broadcast_phone_state,
            chat_title=self._chat_title,
        )
        self._phone_clients: Dict[Any, str] = {}
        self._runner: Optional["web.AppRunner"] = None
        self._started_at: float = 0.0
        self._ws_prepare_failures: int = 0

        # Logs event-loop stalls with the blocking stack (observation only)
        self._loop_monitor = LoopStallMonitor()
        # The mascot on the desktop; settings.json edits reach it through the
        # controller (AgentBase._reload_desktop_mascot).
        self._desktop_mascot = DesktopMascot(self._ui_url, self._desktop_mascot_changed)
        self._controller.desktop_mascot = self._desktop_mascot

        # Track active OAuth tasks for cancellation support
        self._oauth_tasks: Dict[str, asyncio.Task] = {}

        # Staged bundle bytes keyed by short-lived token (inspect → import flow)
        self._staged_bundles: Dict[str, bytes] = {}

        # MCP reloads after a settings change, held until done so a task is
        # not garbage collected mid-run (_schedule_mcp_refresh).
        self._mcp_refresh_tasks: Set[asyncio.Task] = set()
        # MCP server name -> its sign-in that waits for the user.
        self._mcp_sign_ins: Dict[str, asyncio.Task] = {}

        from app.agent_app.framework_host import FrameworkHost

        agent = self._controller.agent
        self._framework_host = getattr(agent, "framework_host", None)
        if self._framework_host is None or self._framework_host.closing:
            self._framework_host = FrameworkHost(agent, self._framework_changed)
            agent.framework_host = self._framework_host
        else:
            self._framework_host.changed = self._framework_changed

        # Sub-agent activity arrives under its own stream id (sub_*); clients
        # that read subagent_link learn which session it belongs to.
        from app.subagent.manager import add_lifecycle_observer

        add_lifecycle_observer(self._on_subagent_lifecycle)

    def _on_subagent_lifecycle(self, event: str, sub: Any) -> None:
        """Tell capable clients a sub-agent started or ended (any thread)."""
        from app.state.agent_state import STATE

        loop = getattr(STATE, "main_loop", None)
        if loop is None or loop.is_closed():
            return
        message = {
            "type": "subagent_link",
            "data": {
                "subId": sub.id,
                "parentId": sub.parent_session_id,
                "agentType": sub.agent_type,
                "state": "running" if event == "spawn" else str(sub.status),
            },
        }
        loop.call_soon_threadsafe(self._broadcast_capable, "subagent_link", message)

    @property
    def theme_adapter(self) -> ThemeAdapter:
        return self._theme_adapter

    @property
    def chat_component(self) -> ChatComponentProtocol:
        return self._chat

    @property
    def action_panel(self) -> ActionPanelProtocol:
        return self._action_panel

    @property
    def status_bar(self) -> StatusBarProtocol:
        return self._status_bar

    @property
    def footage_component(self) -> FootageComponentProtocol:
        return self._footage

    @property
    def ui_hosts(self) -> frozenset:
        """Lowercase ``host:port`` pairs this UI is served from (the /ws Host
        allowlist). The Mini Browser refuses to open them: a page there could
        fetch the session token and drive the agent."""
        return frozenset(self._ws_auth.allowed_hosts)

    async def submit_message(
        self,
        message: str,
        session_id: Optional[str] = None,
        client_id: Optional[str] = None,
        app_view: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Submit a message from the user.

        A message that reaches the agent (not a slash command) closes the
        session's open question sets: the user wrote instead of answering.

        Args:
            message: The user's input message
            session_id: The session the message was typed in (main if omitted)
            client_id: Optional client-generated UUID for reconciling optimistic UI
            app_view: What the Agent App beside the chat showed when the
                message was sent, as its page reported it
        """
        agent_text = None
        if not CommandExecutor.handles(message):
            agent_text = await self._close_open_questions(session_id or "main", message)
        await self._controller.submit_message(
            message,
            self._adapter_id,
            session_id=session_id,
            client_id=client_id,
            agent_text=agent_text,
            app_view=app_view,
        )

    async def _handle_enhance_prompt(self, data: Dict[str, Any], ws) -> None:
        """Enhance a user's prompt using the LLM for clarity and precision.

        The call reasons like the chat the prompt is typed in: its session,
        or a draft chat's picker value.
        """
        session_id = data.get("sessionId") or "main"
        try:
            enhanced: str = await self._controller.handle_prompt_enhance(
                user_message=data["content"],
                session_id=None if self._is_draft(session_id) else session_id,
                reasoning_choice=(
                    self._draft_reasoning(data) if self._is_draft(session_id) else None
                ),
            )
            await self._send_to(
                ws, {"type": "prompt_enhanced", "content": enhanced.strip()}
            )
            return
        except Exception as e:
            logger.warning(f"[BROWSER ADAPTER] enhance_prompt failed: {e}")

    def _handle_reasoning(self, event: UIEvent) -> Optional[asyncio.Task]:
        """Handle reasoning event — add it to the session's activity feed."""
        session_id = event.data.get("session_id") or "main"
        reasoning_id = event.data.get("reasoning_id", "")
        content = event.data.get("content", "")

        return asyncio.create_task(
            self._action_panel.add_item(
                ActionItem(
                    id=reasoning_id,
                    name="Reasoning",
                    status="completed",  # Reasoning is always complete
                    item_type="reasoning",
                    session_id=session_id,
                    output_data=content,  # Store reasoning content in output
                )
            )
        )

    def _handle_run_state_change(self, event: UIEvent) -> Optional[asyncio.Task]:
        """Broadcast a session's run state (typing indicator + stop button).

        ``state`` is "running" | "stopping" | "idle"; ``busy`` is the
        derived boolean kept alongside it for older consumers.
        """
        session_id = event.data.get("session_id") or "main"
        busy = bool(event.data.get("busy", False))
        state = event.data.get("state") or ("running" if busy else "idle")
        return asyncio.create_task(
            self._broadcast(
                {
                    "type": "session_busy",
                    "data": {
                        "sessionId": session_id,
                        "busy": busy,
                        "state": state,
                        # Background task ids a running run waits for between
                        # turns ("Waiting for N background tasks").
                        "waitingOn": list(event.data.get("waiting_on") or []),
                    },
                }
            )
        )

    async def _on_start(self) -> None:
        """Start the browser interface."""
        from app.security.approvals import broker as approval_broker

        # Approval cards (Settings > Security, Auto mode off) show in every
        # connected window and terminal, and notify the user's phones; with
        # none of them, actions that need approval are refused instead of
        # left waiting.
        # An app connected through ACP counts for the chats it shows.
        approval_broker.attach_ui(
            self._broadcast,
            lambda session_id: (
                bool(self._channels)
                or self._acp.shows(session_id)
                or self._phone.can_ask()
            ),
        )
        # Local programs of the same user (the terminal client) read the
        # session token from an owner-only file; /api/session-token answers
        # the CraftBot window and any local program that sends no other
        # site's Origin (ws_auth.py).
        try:
            from app import paths
            from app.ui_layer.adapters.ws_auth import publish_token

            publish_token(paths.STATE_ROOT, self._port, self._ws_auth.token)
        except Exception as exc:
            logger.warning(
                f"[BROWSER ADAPTER] Could not write the session token file: {exc}"
            )
        self._controller.agent.session_manager.add_post_update_todos_hook(
            make_todo_broadcast_hook(self._broadcast)
        )
        self._controller.agent.session_manager.add_post_update_todos_hook(
            self._acp.todos_changed
        )
        self._controller.agent.action_manager.add_run_observer(self._acp.before_action)
        from app.security.policy import get_store

        def security_changed(policy: Any) -> None:
            # Apps that may not connect any longer are disconnected at once.
            self._acp.policy_changed()
            notify_resource_changed(Resource.SECURITY)

        get_store().subscribe(security_changed)
        self._controller.agent.message_outcomes.set_listener(
            lambda settled: self.run_task(self._acp.report_outcome(settled))
        )
        # The construction dock follows each build from the builder's own actions.
        feed = self._framework_host.feed
        feed.broadcast = self._framework_host.broadcast = self._broadcast
        from app.agent_app.framework_build_feed import BuildFeed

        manager = getattr(self._controller.agent, "action_manager", None)
        # Take the hooks when free, or from a previous host's feed; never another observer's.
        if manager is not None and all(
            hook is None or isinstance(getattr(hook, "__self__", None), BuildFeed)
            for hook in (manager._on_action_start, manager._on_action_end)
        ):
            manager._on_action_start, manager._on_action_end = (
                feed.on_start,
                feed.on_end,
            )
        from aiohttp import web
        from app.onboarding import onboarding_manager
        import uuid

        # Display welcome system message if soft onboarding is pending
        if onboarding_manager.needs_soft_onboarding:
            welcome_message = ChatMessage(
                sender="System",
                content="""**Welcome to CraftBot**

CraftBot can perform virtually any computer-based task by configuring the right MCP servers, skills, or connecting to apps.

If you need help setting up MCP servers or skills, just ask the agent.

A quick Q&A will now begin to understand your objectives to serve you better:""",
                style="system",
                timestamp=time.time(),
                message_id=f"welcome-{uuid.uuid4().hex[:8]}",
            )
            self._chat._messages.insert(0, welcome_message)

        self._app = web.Application(middlewares=[self._api_guard(), self._phone_ui()])
        self._app.on_response_prepare.append(_without_rights)

        # API and WebSocket routes (must be registered first)
        self._app.router.add_get("/ws", self._websocket_handler)
        self._app.router.add_get("/api/session-token", self._session_token_handler)
        self._app.router.add_get("/api/state", self._state_handler)
        self._app.router.add_get("/api/debug/loop", self._debug_loop_handler)
        if os.getenv("CRAFTBOT_DEBUG_ENDPOINTS") == "1":
            # Dev-only load and stall generators; never registered otherwise.
            self._app.router.add_post("/api/debug/flood", self._debug_flood_handler)
            self._app.router.add_post("/api/debug/block", self._debug_block_handler)
        self._app.router.add_get("/api/theme.css", self._theme_css_handler)
        self._app.router.add_get(
            "/api/workspace/{path:.*}", self._workspace_file_handler
        )
        self._app.router.add_get(
            "/api/generative-ui/tiles", self._generative_ui_map_handler
        )
        self._app.router.add_get(
            r"/api/generative-ui/tiles/{z:\d+}/{x:\d+}/{y:\d+}",
            self._generative_ui_tile_handler,
        )
        self._app.router.add_get(
            "/api/generative-ui/{path:.*}", self._generative_ui_image_handler
        )

        # Agent App export/import routes
        self._app.router.add_post(
            "/api/agent-app/import", self._agent_app_import_handler
        )
        self._app.router.add_get(
            "/api/agent-app/thumbnail", self._agent_app_thumbnail_handler
        )
        self._app.router.add_post("/api/agent-app/stage", self._agent_app_stage_handler)

        # Workspace and chat HTTP upload routes
        self._app.router.add_post(
            "/api/workspace/upload", self._workspace_upload_handler
        )
        self._app.router.add_post(
            "/api/chat-attachments/upload", self._chat_attachment_upload_handler
        )

        # What the user drops into Settings > General > Import from another agent
        self._app.router.add_post(
            "/api/agent-import/{kind:list|file|folder}", self._agent_import_upload
        )

        # Agent profile bundle import/export routes
        self._app.router.add_get("/api/profile/export", self._profile_export_handler)
        self._app.router.add_post("/api/profile/inspect", self._profile_inspect_handler)
        self._app.router.add_post("/api/profile/import", self._profile_import_handler)

        # Agent App host services: language model, integration actions, requests
        self._integration_bridge.register_routes(self._app)

        # Serve Vite-built frontend (production). The terminal edition has no
        # web UI: its client is the Ink app, which only needs /ws and /api.
        from app import edition

        serve_web_ui = not edition.is_terminal()
        frontend_dist = FRONTEND_DIST
        if serve_web_ui and frontend_dist.exists():
            # Serve static assets from /assets/
            assets_path = frontend_dist / "assets"
            if assets_path.exists():
                self._app.router.add_static("/assets/", assets_path)

            # Serve static files from dist/ (public/ files copied by Vite build)
            # This must come before the SPA catch-all so images, fonts, etc. are served directly
            self._app.router.add_get("/", self._spa_handler)
            self._app.router.add_get(
                "/{path:.*}", _make_static_or_spa(frontend_dist, self._port)
            )
        elif serve_web_ui:
            # Fallback to inline HTML for development without build
            self._app.router.add_get("/", self._index_handler)
            self._app.router.add_get("/{path:.*}", self._index_handler)
        else:
            # A browser that lands here (the desktop icon, the launcher's
            # "Open CraftBot") learns where the terminal edition is opened.
            self._app.router.add_get("/", self._terminal_edition_page)

        # Serve static files if they exist (legacy)
        static_path = Path(__file__).parent.parent / "browser" / "static"
        if serve_web_ui and static_path.exists():
            self._app.router.add_static("/static/", static_path)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self._host, self._port)
        if (
            getattr(self, "_framework_host", None)
            and not self._framework_host.restoring
        ):
            self._framework_host.restoring = asyncio.create_task(
                self._framework_host.startup()
            )
        await site.start()
        self._started_at = time.monotonic()
        self._loop_monitor.start()
        self._phone.start()
        if not edition.is_terminal():  # which serves no page for it
            self._desktop_mascot.start()
        get_resource_notifier().bind(asyncio.get_running_loop(), self._broadcast)
        if self._mini_browser_ws is not None:
            self._mini_browser_ws.on_start()
        await self._report_unreadable_settings()
        # Changes the agent and background jobs make outside UI handlers.
        try:
            self._change_detection = ChangeDetection(self._controller.event_bus)
            self._change_detection.start()
        except Exception as e:
            self._change_detection = None
            logger.warning(f"[BROWSER ADAPTER] change detection unavailable: {e}")

        from app.instance import display_url

        from app.updater import set_update_listener

        set_update_listener(self._broadcast_update_state)
        await self._report_update()

        # Only print URL info if not using browser startup UI (run.py handles it)
        if os.getenv("BROWSER_STARTUP_UI", "0") != "1":
            print(f"\nCraftBot Browser Interface running at {display_url(self._port)}")
            print("Open this URL in your browser to interact with CraftBot.\n")

        await self._report_crashes()

        # Emit ready event
        self._controller.event_bus.emit(
            UIEvent(
                type=UIEventType.INTERFACE_READY,
                data={
                    "adapter": "browser",
                    "url": display_url(self._port),
                },
                source_adapter=self._adapter_id,
            )
        )

        self._agent_import_offer = asyncio.create_task(self._offer_agent_import())

        # Keep running
        while self._running and self._controller.agent.is_running:
            await asyncio.sleep(1)

    async def _report_unreadable_settings(self) -> None:
        """Tell the user, in the main chat, that settings.json was not loaded.
        The reason is in the log."""
        from app.config import SETTINGS_CONFIG_PATH
        from app.onboarding import onboarding_manager
        from app.settings_store import unreadable_reason

        if unreadable_reason(SETTINGS_CONFIG_PATH) is None:
            return
        await self._display_chat_message(
            onboarding_manager.state.agent_name or "Agent",
            tui("settings_file_unreadable"),
            "agent",
        )

    async def _on_stop(self) -> None:
        """Stop the browser interface."""
        await self._phone.shutdown()
        await self._desktop_mascot.close()
        if getattr(self, "_framework_host", None):
            if self._framework_host is getattr(
                self._controller.agent, "framework_host", None
            ):
                from app.agent_app.framework_host import no_ui_change

                self._framework_host.changed = no_ui_change
            else:
                await self._framework_host.close()
        if self._framework_app_list_task is not None:
            self._framework_app_list_task.cancel()
            await asyncio.gather(self._framework_app_list_task, return_exceptions=True)
            self._framework_app_list_task = None
        if getattr(self, "_integration_bridge", None) is not None:
            await self._integration_bridge.cleanup()

        # Close the Mini Browser while the loop still runs (Chromium holds a
        # lock on its profile until it exits).
        if getattr(self, "_mini_browser_ws", None) is not None:
            await self._mini_browser_ws.shutdown()

        self._loop_monitor.stop()
        if getattr(self, "_change_detection", None) is not None:
            self._change_detection.stop()
            self._change_detection = None
        get_resource_notifier().unbind()

        # Close all WebSocket connections
        for ws in self._ws_clients.copy():
            await ws.close()
        self._ws_clients.clear()
        for channel in list(self._channels.values()):
            await channel.close()
        self._channels.clear()
        await self._acp.close()

        # Shut down the aiohttp server and release the port
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def _report_crashes(self) -> None:
        """Say once, in the main chat, that CraftBot is back after a crash.
        The reports stay in their folder."""
        from app import supervisor
        from app.onboarding import onboarding_manager

        try:
            crashed = await asyncio.to_thread(supervisor.take_new_reports)
        except OSError as e:
            logger.warning(f"[CRASH] Reports not read: {e}")
            return
        if crashed:
            await self._display_chat_message(
                onboarding_manager.state.agent_name or "Agent",
                tui("crash_restarted"),
                "agent",
            )

    async def _websocket_handler(
        self, request: "web.Request"
    ) -> "web.WebSocketResponse":
        """Handle WebSocket connections."""
        from aiohttp import web, WSMsgType
        import asyncio

        # Reject foreign pages before upgrading (browsers apply no CORS here).
        rejected = self._ws_auth.check_ws_handshake(request.headers)
        if rejected:
            logger.warning(
                f"[BROWSER ADAPTER] Rejected /ws handshake ({rejected}): "
                f"origin={request.headers.get('Origin')!r} "
                f"host={request.headers.get('Host')!r}"
            )
            raise web.HTTPForbidden(reason="WebSocket handshake not allowed")

        ws = web.WebSocketResponse(
            max_msg_size=100 * 1024 * 1024,
            heartbeat=30.0,  # Send ping every 30s to keep connection alive
            protocols=(WS_PROTOCOL,),
        )

        try:
            await ws.prepare(request)
        except ClientConnectionResetError:
            # Benign: the client (browser) aborted the TCP connection before the WebSocket
            # handshake could complete. Happens routinely in dev with React.StrictMode /
            # Vite HMR double-mounting WS providers, and on page navigations. Nothing to do.
            self._ws_prepare_failures += 1
            return ws
        except Exception as e:
            import traceback as _tb

            self._ws_prepare_failures += 1
            try:
                peer = (
                    request.transport.get_extra_info("peername")
                    if request.transport
                    else None
                )
            except Exception:
                peer = None
            user_agent = request.headers.get("User-Agent", "")
            attempt_id = request.query.get("attempt", "")
            uptime_s = (
                (time.monotonic() - self._started_at) if self._started_at else -1.0
            )
            print(
                "[BROWSER ADAPTER] Failed to prepare WebSocket: "
                f"err={type(e).__name__}: {e} | peer={peer} | attempt_id={attempt_id} "
                f"| clients={len(self._ws_clients)} | uptime_s={uptime_s:.1f} "
                f"| failures={self._ws_prepare_failures} | ua={user_agent!r}\n"
                f"{_tb.format_exc()}"
            )
            return ws

        if request.query.get("client") == ACP_CLIENT:
            await self._serve_acp(ws)
            return ws

        # The connect snapshot's blocking read runs in a worker thread BEFORE
        # this client joins the broadcast set: from joining until init is
        # queued nothing awaits, so init still precedes every broadcast.
        try:
            last_seen_message_ids = await self._initial_state_reads()
        except Exception:
            await ws.close()
            return ws

        is_first_client = len(self._ws_clients) == 0
        self._ws_clients.add(ws)
        channel = ClientChannel(ws)
        self._channels[ws] = channel
        phone = request.headers.get(DEVICE_HEADER)
        if phone:
            self._phone_clients[ws] = phone

        # Trigger soft onboarding on first client connection so the UI
        # is ready to receive the onboarding messages.
        if is_first_client:
            from app.onboarding import onboarding_manager

            if onboarding_manager.needs_soft_onboarding:
                agent = self._controller.agent
                if agent:
                    import asyncio

                    asyncio.create_task(agent.trigger_soft_onboarding())

        # Send initial state (through the channel, so it stays ordered with
        # broadcasts queued for this client)
        try:
            initial_state = self._get_initial_state(last_seen_message_ids)
            channel.send_json(
                {
                    "type": "init",
                    "data": initial_state,
                }
            )
            channel.send_json(
                {
                    "type": "skill_meta",
                    "data": self._get_skill_meta(),
                }
            )
            # Do not wait for CLI probes before entering the socket reader.
            self._schedule_framework_app_list()
            for operation in getattr(self, "_framework_lifecycle_pending", {}).values():
                channel.send_json(
                    {"type": "agent_app_framework_lifecycle", "data": operation}
                )
        except Exception:
            self._ws_clients.discard(ws)
            self._channels.pop(ws, None)
            await channel.close()
            return ws

        # Message loop
        try:
            async for msg in ws:
                try:
                    if msg.type == WSMsgType.TEXT:
                        data = json.loads(msg.data)
                        if data.get("type") == "ping":
                            # Liveness probe, answered by the reader itself: the
                            # reply only fails to arrive when the loop is blocked.
                            channel.send_json({"type": "pong"})
                        elif data.get("type") == "user_active":
                            self._phone.user_active(ws)
                        elif data.get("type") == "user_left":
                            self._phone.user_left(ws, float(data["idleMs"]) / 1000)
                        elif data.get("type") == "client_hello":
                            self._handle_client_hello(channel, data)
                        else:
                            if data.get("type") in _USER_INPUT:
                                self._phone.user_active(ws)
                            self._dispatch_in_lane(ws, data)
                    elif msg.type == WSMsgType.ERROR:
                        break
                    elif msg.type == WSMsgType.CLOSE:
                        break
                except json.JSONDecodeError as e:
                    # Continue on JSON errors, don't close connection
                    import traceback

                    error_detail = f"JSON decode error: {e}"
                    print(f"[BROWSER ADAPTER] {error_detail}")
                    await self._broadcast_error_to_chat(error_detail)
                except Exception as e:
                    # Continue on message errors, don't close connection
                    import traceback

                    error_detail = f"WebSocket message error: {type(e).__name__}: {e}\n{traceback.format_exc()}"
                    print(f"[BROWSER ADAPTER] {error_detail}")
                    await self._broadcast_error_to_chat(error_detail)
        except asyncio.CancelledError:
            print("[BROWSER ADAPTER] WebSocket cancelled")
        except (ClientConnectionResetError, ConnectionResetError) as e:
            print(
                f"[BROWSER ADAPTER] WebSocket connection reset: {type(e).__name__}: {e}"
            )
        except Exception as e:
            import traceback

            print(
                f"[BROWSER ADAPTER] WebSocket loop error: {type(e).__name__}: {e}\n{traceback.format_exc()}"
            )
        finally:
            self._ws_clients.discard(ws)
            mini_browser = getattr(self, "_mini_browser_ws", None)
            if mini_browser is not None:
                mini_browser.forget(ws)
            self._phone_clients.pop(ws, None)
            self._phone.user_left(ws)
            closing = self._channels.pop(ws, None)
            if closing is not None:
                if closing.client == "mascot":
                    self._desktop_mascot.page_went()
                await closing.close()
            for key in [k for k in self._lane_locks if k[0] == id(ws)]:
                del self._lane_locks[key]

        return ws

    async def _serve_acp(self, ws: Any) -> None:
        """The connection of `craftbot acp` (acp_clients.py): no snapshot, no
        windows' frames, and only the requests an app may make. Each request
        runs as its own task: a stop never waits behind another one."""
        from aiohttp import WSMsgType

        if self._acp.closed:
            return
        if not self._acp.allowed():
            await ws.send_json({"type": "acp_off"})
            return
        channel = ClientChannel(ws)
        self._acp.attach(ws, channel)
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("type") == "ping":
                    channel.send_json({"type": "pong"})
                else:
                    if data.get("type") in _USER_INPUT:
                        self._phone.user_active(ws)
                    self.run_task(self._acp.handle(ws, data))
        finally:
            self._phone.user_left(ws)
            await self._acp.detach(ws)

    def run_task(self, work: Any) -> asyncio.Task:
        """Run a coroutine as its own task, held until it is done."""
        task = asyncio.ensure_future(work)
        self._lane_tasks.add(task)
        task.add_done_callback(self._lane_tasks.discard)
        return task

    @staticmethod
    def on_loop(call: Callable[..., None], *args: Any) -> None:
        """Run ``call`` on the event loop, from any thread."""
        from app.state.agent_state import STATE

        loop = getattr(STATE, "main_loop", None)
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(call, *args)

    async def submit_from_app(
        self,
        content: str,
        attachments: List[Dict[str, Any]],
        session_id: str,
        client_id: str,
    ) -> None:
        """A message written in an app connected through ACP: it goes the way
        of one written in a CraftBot window."""
        if attachments:
            await self._handle_chat_message_with_attachments(
                content, attachments, session_id, client_id, [], None, None
            )
        else:
            await self.submit_message(
                content, session_id=session_id, client_id=client_id
            )

    def _handle_client_hello(
        self, channel: ClientChannel, data: Dict[str, Any]
    ) -> None:
        """A client introduces itself and declares the extra frames it reads.

        The terminal client, the desktop app's window ("desktop-app") and the
        mascot on the desktop ("mascot") say hello; the browser never does,
        so it never receives a capability-gated frame
        (``_broadcast_capable``).
        """
        from app.config import get_app_version

        client = data.get("client")
        capabilities = data.get("capabilities")
        channel.declare(
            client if isinstance(client, str) else "",
            capabilities if isinstance(capabilities, list) else [],
        )
        if client == "mascot":
            self._desktop_mascot.page_came()
        channel.send_json(
            {
                "type": "client_hello",
                "data": {
                    "protocol": CLIENT_PROTOCOL,
                    "edition": edition.current(),
                    "version": get_app_version(),
                    "capabilities": sorted(channel.capabilities),
                },
            }
        )

    def _ui_url(self, waited: bool) -> Optional[str]:
        """Where run.py serves the UI, once it does; else, after waiting for
        it, this backend itself."""
        from app.instance import read_ui

        ui = read_ui()
        if ui:
            return ui["url"]
        return f"http://localhost:{self._port}" if waited else None

    async def _desktop_mascot_changed(self, state: Dict[str, Any]) -> None:
        await self._broadcast({"type": "desktop_mascot", "data": state})

    async def _handle_desktop_open(self, path: Any) -> None:
        """Show a page of CraftBot, asked for from the mascot on the desktop:
        in the desktop app's window when that runs, else in the browser."""
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or path.startswith(("//", "/\\"))
        ):
            return
        windows = [c for c in self._channels.values() if c.client == "desktop-app"]
        for channel in windows:
            channel.send_json({"type": "navigate", "data": {"path": path}})
        await asyncio.to_thread(_show_craftbot, None if windows else path)

    def _broadcast_capable(self, capability: str, message: Dict[str, Any]) -> None:
        """Queue a message for every client that declared ``capability``."""
        text = None
        for channel in list(self._channels.values()):
            if capability in channel.capabilities:
                text = text or json.dumps(message)
                channel.send_text(text)

    def _dispatch_in_lane(self, ws: Any, data: Dict[str, Any]) -> None:
        """Handle a browser message as its own task, serialized only with
        earlier messages from this connection in the same lane (ws_lanes.py)."""
        key = (id(ws), message_lane(data))
        lock = self._lane_locks.get(key)
        if lock is None:
            lock = self._lane_locks[key] = asyncio.Lock()
        task = asyncio.create_task(self._run_in_lane(lock, data, ws))
        self._lane_tasks.add(task)
        task.add_done_callback(self._lane_tasks.discard)

    async def _run_in_lane(
        self, lock: asyncio.Lock, data: Dict[str, Any], ws: Any
    ) -> None:
        request_id = data.get("requestId")
        _REQUEST_ID.set(request_id if isinstance(request_id, str) else None)
        async with lock:
            try:
                await self._handle_ws_message(data, ws)
            except Exception as e:
                # Report and carry on; one failing message never stops others.
                import traceback

                error_detail = f"WebSocket message error: {type(e).__name__}: {e}\n{traceback.format_exc()}"
                print(f"[BROWSER ADAPTER] {error_detail}")
                await self._broadcast_error_to_chat(error_detail)

    async def _handle_ws_message(self, data: Dict[str, Any], ws=None) -> None:
        """Handle incoming WebSocket message."""
        msg_type = data.get("type")

        if msg_type == "message":
            # User sent a message (may include attachments)
            content = data.get("content", "")
            attachments = data.get("attachments", [])
            references = data.get("references", [])
            session_id = data.get("sessionId") or "main"
            client_id = data.get("clientId")
            # What the Agent App beside the chat showed when this was sent
            # (its page's own report). It goes to the agent's copy of the
            # message only; the bubble and the stored message keep the text.
            app_view = data.get("appView")
            if not isinstance(app_view, dict):
                app_view = None

            # Reply-to-bubble: append the quoted agent message so both the
            # stored user message and the agent's event stream record which
            # message was replied to. No routing — the session is explicit.
            reply_context = data.get("replyContext") or {}
            original = (
                (reply_context.get("originalMessage") or "").strip()
                if isinstance(reply_context, dict)
                else ""
            )
            if original and content:
                content = (
                    f"{content}\n\n[REPLYING TO PREVIOUS AGENT MESSAGE]:\n{original}"
                )

            # Draft chat: the sidebar's "New Chat" only opens an empty view —
            # the session is created lazily here, on the FIRST message.
            # session_created is broadcast (with the sender's clientId) before
            # the message so the draft view can navigate to the real session.
            if self._is_draft(session_id):
                try:
                    session = await self._create_drafted_session(data)
                except ProjectFolderError as e:
                    await self._send_to(
                        ws,
                        {
                            "type": "message_rejected",
                            "data": {
                                "sessionId": session_id,
                                "clientId": client_id,
                                "error": str(e),
                            },
                        },
                    )
                    return
                session_id = session.id
                await self.broadcast_session_created(session, client_id)

            # Dispatch chat submission as a background task so the WS message loop
            # can immediately read the next frame. Otherwise rapid-fire sends are
            # serialised behind each message's per-session processing, which
            # makes optimistic bubbles un-gray one-by-one instead of all at once.
            if attachments or references:
                asyncio.create_task(
                    self._handle_chat_message_with_attachments(
                        content,
                        attachments,
                        session_id,
                        client_id,
                        references,
                        ws,
                        app_view,
                    )
                )
            elif content:
                asyncio.create_task(
                    self.submit_message(
                        content,
                        session_id=session_id,
                        client_id=client_id,
                        app_view=app_view,
                    )
                )

        elif msg_type == "session_stop":
            # User force-stops the session's in-flight run (the chat input's
            # stop button). Runs as a background task: stopping awaits full
            # settlement (process kills) and must not block the WS read loop.
            session_id = data.get("sessionId") or "main"
            asyncio.create_task(self._controller.stop_run(session_id))

        elif msg_type == "background_task_stop":
            # The user stops one background task (its row, or the chat
            # input's task list). Awaits the task's stop off the read loop.
            asyncio.create_task(
                self._controller.stop_background_task(
                    data.get("sessionId") or "main", str(data.get("taskId") or "")
                )
            )

        elif msg_type == "chat_attachment_upload":
            # Upload attachment for chat message
            await self._handle_chat_attachment_upload(data)

        elif msg_type == "command":
            # User sent a slash command. Mirror the "message" branch's lazy
            # draft-session creation, but only for commands that operate on or
            # produce the conversation they were typed in (skills, /clear —
            # they declare requires_session). A draft must materialize a real
            # session before those run: otherwise a skill turn leaks into the
            # main session and session-scoped output orphans in the never-
            # committed draft. Global informational commands (/help, /mcp, …)
            # run in place — their output stays in the draft as immediate
            # feedback without spawning an empty session in the sidebar. An
            # Agent App's panel shows no conversation, so there every command
            # makes its session.
            command = data.get("command", "")
            session_id = data.get("sessionId") or "main"
            client_id = data.get("clientId")
            if command:
                if self._is_draft(session_id):
                    name = command.strip().split()[0].lower() if command.strip() else ""
                    cmd = self._controller.command_registry.get(name) if name else None
                    if data.get("agentApp") or (cmd and cmd.requires_session):
                        try:
                            session = await self._create_drafted_session(data)
                        except ProjectFolderError as e:
                            self._controller.event_bus.emit(
                                UIEvent(
                                    type=UIEventType.ERROR_MESSAGE,
                                    data={"message": str(e)},
                                    source_adapter=self._adapter_id,
                                    task_id=session_id,
                                )
                            )
                            return
                        session_id = session.id
                        await self._broadcast(
                            {
                                "type": "session_created",
                                "data": {
                                    "session": self._session_info(session),
                                    "clientId": client_id,
                                    # Only skills launch a turn; a state command
                                    # like /clear commits a session but starts no
                                    # run, so the draft handoff must not show a
                                    # phantom typing indicator on it.
                                    "startsRun": bool(cmd and cmd.starts_run),
                                },
                            }
                        )
                await self.submit_message(command, session_id=session_id)

        elif msg_type == "enhance_prompt":
            content = data.get("content", "")
            if content and ws:
                await self._handle_enhance_prompt(data, ws)

        elif msg_type == "chat_history":
            session_id = data.get("sessionId") or "main"
            before_timestamp = data.get("beforeTimestamp")
            limit = data.get("limit", 50)
            await self._handle_chat_history(session_id, before_timestamp, limit, ws)

        # Session management (creation is lazy — see the "message" branch)
        elif msg_type == "session_delete":
            await self._handle_session_delete(data)

        elif msg_type == "session_fork":
            await self._handle_session_fork(data)

        elif msg_type == "session_rename":
            await self._handle_session_rename(data)

        elif msg_type == "session_clear":
            await self._handle_session_clear(data)

        elif msg_type == "session_seen":
            await self._handle_session_seen(data)

        elif msg_type == "generative_ui_close":
            await self._handle_generative_ui_close(data)

        elif msg_type == "session_list":
            await self._handle_session_list(ws)

        elif msg_type == "session_reasoning_set":
            await self._handle_session_reasoning_set(data)

        elif msg_type == "session_app_set":
            await self._handle_session_app_set(data)

        elif msg_type == "folder_browse":
            await self._handle_folder_browse(data, ws)

        elif msg_type == "session_previews":
            await self._handle_session_previews(data, ws)

        elif msg_type == "reasoning_options_get":
            await self._handle_reasoning_options_get(ws)

        # File operations
        elif msg_type == "file_list":
            directory = data.get("directory", "")
            offset = data.get("offset", 0)
            limit = data.get("limit", 50)
            search = data.get("search", "")
            await self._handle_file_list(
                directory, offset=offset, limit=limit, search=search
            )

        elif msg_type == "file_read":
            file_path = data.get("path", "")
            await self._handle_file_read(file_path)

        elif msg_type == "file_write":
            file_path = data.get("path", "")
            content = data.get("content", "")
            await self._handle_file_write(file_path, content)

        elif msg_type == "file_create":
            file_path = data.get("path", "")
            file_type = data.get("fileType", "file")  # "file" or "directory"
            await self._handle_file_create(file_path, file_type)

        elif msg_type == "file_delete":
            file_path = data.get("path", "")
            await self._handle_file_delete(file_path)

        elif msg_type == "file_rename":
            old_path = data.get("oldPath", "")
            new_name = data.get("newName", "")
            await self._handle_file_rename(old_path, new_name)

        elif msg_type == "file_batch_delete":
            paths = data.get("paths", [])
            await self._handle_file_batch_delete(paths)

        elif msg_type == "file_move":
            src_path = data.get("srcPath", "")
            dest_path = data.get("destPath", "")
            await self._handle_file_move(src_path, dest_path)

        elif msg_type == "file_copy":
            src_path = data.get("srcPath", "")
            dest_path = data.get("destPath", "")
            await self._handle_file_copy(src_path, dest_path)

        elif msg_type == "file_upload":
            file_path = data.get("path", "")
            content_b64 = data.get("content", "")
            await self._handle_file_upload(file_path, content_b64)

        elif msg_type == "file_download":
            file_path = data.get("path", "")
            await self._handle_file_download(file_path)

        elif msg_type == "open_file":
            file_path = data.get("path", "")
            await self._handle_open_file(file_path)

        elif msg_type == "open_folder":
            file_path = data.get("path", "")
            await self._handle_open_folder(file_path)

        # Chat browser panels: live view, browser controls and the password
        # vault (app/mini_browser/ws.py answers every failure itself).
        elif isinstance(msg_type, str) and msg_type.startswith("mini_browser_"):
            mini_browser = getattr(self, "_mini_browser_ws", None)
            if mini_browser is not None:
                await mini_browser.handle(ws, msg_type, data)

        elif msg_type == "option_click":
            value = data.get("value", "")
            message_id = data.get("messageId", "")
            await self._handle_option_click(value, message_id)

        elif msg_type in _SECURITY_MESSAGES:
            await self._handle_security_message(msg_type, data)

        elif isinstance(msg_type, str) and msg_type.startswith("phone_"):
            await self._handle_phone_message(msg_type, data, ws)

        elif msg_type == "question_response":
            await self._handle_question_response(
                data.get("sessionId", ""),
                data.get("messageId", ""),
                data.get("answers"),
            )

        # Settings operations
        elif msg_type == "settings_get":
            await self._handle_settings_get()

        elif msg_type == "desktop_open":
            await self._handle_desktop_open(data.get("path"))

        elif msg_type == "desktop_shortcut":
            self._desktop_mascot.shortcut_result(data.get("free") is True)

        elif msg_type == "settings_update":
            settings = data.get("settings", {})
            await self._handle_settings_update(settings)

        elif msg_type == "agent_file_read":
            filename = data.get("filename", "")
            await self._handle_agent_file_read(filename)

        elif msg_type == "agent_file_write":
            filename = data.get("filename", "")
            content = data.get("content", "")
            await self._handle_agent_file_write(filename, content)

        elif msg_type == "agent_file_restore":
            filename = data.get("filename", "")
            await self._handle_agent_file_restore(filename)

        elif isinstance(msg_type, str) and msg_type.startswith("agent_import_"):
            await self._handle_agent_import_message(msg_type, data, ws)

        elif msg_type == "reset":
            await self._handle_reset(data)

        elif msg_type == "create_skill_from_session":
            await self._handle_create_skill_from_session(data)

        # Scheduler/Proactive operations
        elif msg_type == "scheduler_config_get":
            await self._handle_scheduler_config_get()

        elif msg_type == "scheduler_config_update":
            updates = data.get("updates", {})
            await self._handle_scheduler_config_update(updates)

        elif msg_type == "cron_jobs_get":
            frequency = data.get("frequency")
            await self._handle_cron_jobs_get(frequency)

        elif msg_type == "cron_job_add":
            job_data = data.get("job", {})
            await self._handle_cron_job_add(job_data)

        elif msg_type == "cron_job_update":
            job_id = data.get("jobId", "")
            updates = data.get("updates", {})
            await self._handle_cron_job_update(job_id, updates)

        elif msg_type == "cron_job_remove":
            job_id = data.get("jobId", "")
            await self._handle_cron_job_remove(job_id)

        elif msg_type == "cron_jobs_reset":
            await self._handle_cron_jobs_reset()

        elif msg_type == "heartbeat_checklist_get":
            await self._handle_heartbeat_checklist_get(ws)

        elif msg_type == "heartbeat_checklist_set":
            await self._handle_heartbeat_checklist_set(data.get("checklist", ""))

        elif msg_type == "proactive_file_read":
            await self._handle_proactive_file_read()

        elif msg_type == "proactive_mode_get":
            await self._handle_proactive_mode_get()

        elif msg_type == "proactive_mode_set":
            enabled = data.get("enabled", True)
            await self._handle_proactive_mode_set(enabled)

        elif msg_type == "proactive_schedule_get":
            await self._handle_proactive_schedule_get(ws)

        elif msg_type == "proactive_schedule_set":
            await self._handle_proactive_schedule_set(data)

        # Memory operations
        elif msg_type == "memory_mode_get":
            await self._handle_memory_mode_get()

        elif msg_type == "memory_mode_set":
            enabled = data.get("enabled", True)
            await self._handle_memory_mode_set(enabled)

        elif msg_type == "memory_items_get":
            await self._handle_memory_items_get()

        elif msg_type == "memory_item_add":
            category = data.get("category", "")
            content = data.get("content", "")
            await self._handle_memory_item_add(category, content)

        elif msg_type == "memory_item_update":
            item_id = data.get("itemId", "")
            category = data.get("category")
            content = data.get("content")
            superseded = data.get("superseded")
            await self._handle_memory_item_update(
                item_id, category, content, superseded
            )

        elif msg_type == "memory_item_remove":
            item_id = data.get("itemId", "")
            await self._handle_memory_item_remove(item_id)

        elif msg_type == "memory_entity_remove":
            name = data.get("name", "")
            await self._handle_memory_entity_remove(name)

        elif msg_type == "memory_reset":
            await self._handle_memory_reset()

        elif msg_type == "memory_stats_get":
            await self._handle_memory_stats_get()

        elif msg_type == "memory_process_trigger":
            await self._handle_memory_process_trigger()

        elif msg_type == "memory_process_stop":
            await self._handle_memory_process_stop()

        elif msg_type == "memory_schedule_get":
            await self._handle_memory_schedule_get(ws)

        elif msg_type == "memory_schedule_set":
            await self._handle_memory_schedule_set(data)

        elif msg_type == "memory_graph_get":
            await self._handle_memory_graph_get()

        elif msg_type == "memory_indexed_files_get":
            await self._handle_memory_indexed_files_get()

        elif msg_type == "memory_indexed_files_set":
            paths = data.get("paths", [])
            await self._handle_memory_indexed_files_set(paths)

        elif msg_type == "memory_index_file_add":
            path = data.get("path", "")
            await self._handle_memory_index_file_mutate("add", path)

        elif msg_type == "memory_index_file_remove":
            path = data.get("path", "")
            await self._handle_memory_index_file_mutate("remove", path)

        # Model settings operations
        elif msg_type == "model_providers_get":
            await self._handle_model_providers_get()

        elif msg_type == "model_settings_get":
            await self._handle_model_settings_get()

        elif msg_type == "model_settings_update":
            await self._handle_model_settings_update(data)

        elif msg_type == "model_api_key_remove":
            await self._handle_model_api_key_remove(data.get("provider", ""))

        elif msg_type == "model_connection_test":
            provider = data.get("provider", "")
            api_key = data.get("apiKey")
            base_url = data.get("baseUrl")
            model = data.get("model")
            aws_credentials = data.get("awsCredentials")
            await self._handle_model_connection_test(
                provider, api_key, base_url, model, aws_credentials
            )

        elif msg_type == "model_validate_save":
            await self._handle_model_validate_save(data)

        elif msg_type == "ollama_models_get":
            base_url = data.get("baseUrl")
            await self._handle_ollama_models_get(base_url)

        elif msg_type == "provider_models_get":
            await self._handle_provider_models_get(
                provider=data.get("provider", ""),
                base_url=data.get("baseUrl"),
                api_key=data.get("apiKey"),
            )

        elif msg_type == "openrouter_models_get":
            await self._handle_openrouter_models_get(
                base_url=data.get("baseUrl"),
                force_refresh=bool(data.get("forceRefresh", False)),
            )

        elif msg_type == "openrouter_credits_get":
            await self._handle_openrouter_credits_get(
                api_key=data.get("apiKey"),
                base_url=data.get("baseUrl"),
            )

        elif msg_type == "decision_reasoning_get":
            await self._handle_decision_reasoning_get()

        elif msg_type == "decision_reasoning_set":
            await self._handle_decision_reasoning_set(data)

        # Subscription OAuth (ChatGPT Plus/Pro, SuperGrok)
        elif msg_type == "model_subscription_connect":
            await self._handle_model_subscription_connect(data.get("provider", ""))

        elif msg_type == "model_subscription_disconnect":
            await self._handle_model_subscription_disconnect(data.get("provider", ""))

        elif msg_type == "model_subscription_status":
            await self._handle_model_subscription_status(data.get("provider", ""))

        elif msg_type == "model_subscription_setup":
            await self._handle_model_subscription_setup(data.get("provider", ""))

        elif msg_type == "model_subscription_prepare":
            await self._handle_model_subscription_prepare(data.get("provider", ""))

        elif msg_type == "model_subscription_complete":
            await self._handle_model_subscription_complete(
                data.get("provider", ""),
                data.get("code", ""),
                data.get("attemptId"),
            )

        # MCP settings operations
        elif msg_type == "mcp_list":
            await self._handle_mcp_list()

        elif msg_type == "mcp_enable":
            name = data.get("name", "")
            await self._handle_mcp_enable(name)

        elif msg_type == "mcp_sign_in":
            # It waits for the user in the browser: never in this lane.
            asyncio.create_task(self._handle_mcp_sign_in(data.get("name", "")))

        elif msg_type == "mcp_sign_in_cancel":
            self._cancel_mcp_sign_in(data.get("name", ""))

        elif msg_type == "mcp_sign_out":
            await self._handle_mcp_sign_out(data.get("name", ""))

        elif msg_type == "mcp_disable":
            name = data.get("name", "")
            await self._handle_mcp_disable(name)

        elif msg_type == "mcp_remove":
            name = data.get("name", "")
            await self._handle_mcp_remove(name)

        elif msg_type == "mcp_add_json":
            name = data.get("name", "")
            config = data.get("config", "{}")
            await self._handle_mcp_add_json(name, config)

        elif msg_type == "mcp_update_env":
            name = data.get("name", "")
            env_key = data.get("key", "")
            env_value = data.get("value", "")
            await self._handle_mcp_update_env(name, env_key, env_value)

        elif msg_type == "mcp_save_server":
            await self._handle_mcp_save_server(
                data.get("server") or {}, bool(data.get("create"))
            )

        # Slash command list (for autocomplete)
        elif msg_type == "command_list":
            await self._handle_command_list()

        # Same payload the connect handler pushes, on request (refetch).
        elif msg_type == "skill_meta_get":
            await self._send_to(
                ws, {"type": "skill_meta", "data": self._get_skill_meta()}
            )

        # Skill settings operations
        elif msg_type == "skill_list":
            await self._handle_skill_list()

        elif msg_type == "skill_info":
            name = data.get("name", "")
            await self._handle_skill_info(name)

        elif msg_type == "skill_enable":
            name = data.get("name", "")
            await self._handle_skill_enable(name)

        elif msg_type == "skill_disable":
            name = data.get("name", "")
            await self._handle_skill_disable(name)

        elif msg_type == "skill_reload":
            await self._handle_skill_reload()

        elif msg_type == "skill_install":
            source = data.get("source", "")
            await self._handle_skill_install(
                source, override_scan=data.get("override_scan") is True
            )

        elif msg_type == "skill_create":
            name = data.get("name", "")
            description = data.get("description", "")
            content = data.get("content", "")
            await self._handle_skill_create(name, description, content)

        elif msg_type == "skill_remove":
            name = data.get("name", "")
            await self._handle_skill_remove(name)

        elif msg_type == "skill_dirs":
            await self._handle_skill_dirs()

        elif msg_type == "skill_template":
            name = data.get("name", "")
            description = data.get("description", "")
            await self._handle_skill_template(name, description)

        elif msg_type == "skill_run":
            name = data.get("name", "")
            args_text = data.get("args", "")
            session_id = data.get("sessionId") or "main"
            await self._handle_skill_run(name, args_text, session_id)

        # Integration handlers
        elif msg_type == "integration_list":
            await self._handle_integration_list()

        elif msg_type == "integration_info":
            integration_id = data.get("id", "")
            await self._handle_integration_info(integration_id)

        elif msg_type == "integration_connect_token":
            integration_id = data.get("id", "")
            credentials = data.get("credentials", {})
            await self._handle_integration_connect_token(integration_id, credentials)

        elif msg_type == "integration_connect_oauth":
            integration_id = data.get("id", "")
            await self._handle_integration_connect_oauth(integration_id)

        elif msg_type == "integration_connect_interactive":
            integration_id = data.get("id", "")
            await self._handle_integration_connect_interactive(integration_id)

        elif msg_type == "integration_connect_cancel":
            integration_id = data.get("id", "")
            await self._handle_integration_connect_cancel(integration_id)

        elif msg_type == "integration_disconnect":
            integration_id = data.get("id", "")
            account_id = data.get("account_id")
            request_id = data.get("request_id")
            await self._handle_integration_disconnect(
                integration_id, account_id, request_id
            )

        # Multi-account integration handlers
        elif msg_type == "integration_accounts_add":
            integration_id = data.get("integration_id", "")
            request_id = data.get("request_id")
            await self._handle_integration_accounts_add(integration_id, request_id)

        elif msg_type == "integration_apply_account_changes":
            integration_id = data.get("integration_id", "")
            request_id = data.get("request_id")
            changes = data.get("changes") or {}
            await self._handle_integration_apply_account_changes(
                integration_id, request_id, changes
            )

        # Generic per-integration config (replaces the old bespoke jira/github settings handlers)
        elif msg_type == "integration_get_config":
            integration_id = data.get("id")
            await self._handle_integration_get_config(
                integration_id, data.get("requestId")
            )

        elif msg_type == "integration_update_config":
            integration_id = data.get("id")
            values = data.get("values") or {}
            await self._handle_integration_update_config(
                integration_id,
                values,
                data.get("expected_values"),
                data.get("requestId"),
            )

        elif msg_type == "figma_canvas_control":
            await self._handle_figma_canvas_control(data)

        elif msg_type == "composio_apps":
            await self._handle_composio_apps(data, ws)

        # Playbook catalogue handlers
        elif msg_type == "playbook_list":
            await self._handle_playbook_list()

        # QR login handlers (whatsapp_web, wechat) — session-scoped: QR/status
        # results go to the requesting connection only, never broadcast (a
        # second settings tab used to pick up the broadcast, run its own poll
        # loop and double-complete the link).
        elif msg_type == "integration_qr_start":
            await self._handle_qr_start(
                data.get("id", ""), ws, force=bool(data.get("force", False))
            )

        elif msg_type == "integration_qr_status":
            await self._handle_qr_status(
                data.get("id", ""), data.get("session_id", ""), ws
            )

        elif msg_type == "integration_qr_code":
            await self._handle_qr_code(
                data.get("id", ""),
                data.get("session_id", ""),
                str(data.get("code", "")),
                ws,
            )

        elif msg_type == "integration_qr_cancel":
            await self._handle_qr_cancel(
                data.get("id", ""), data.get("session_id", ""), ws
            )

        elif msg_type == "usage_stats_get":
            await self._handle_usage_stats_get(ws)

        # Onboarding handlers
        elif msg_type == "onboarding_step_get":
            await self._handle_onboarding_step_get()

        elif msg_type == "onboarding_step_submit":
            value = data.get("value")
            await self._handle_onboarding_step_submit(value)

        elif msg_type == "onboarding_skip":
            await self._handle_onboarding_skip()

        elif msg_type == "onboarding_back":
            await self._handle_onboarding_back()

        # Local LLM (Ollama) helpers
        elif msg_type == "local_llm_check":
            await self._handle_local_llm_check()
        elif msg_type == "local_llm_test":
            url = data.get("url", "http://localhost:11434")
            await self._handle_local_llm_test(url)
        elif msg_type == "local_llm_install":
            await self._handle_local_llm_install()
        elif msg_type == "local_llm_start":
            await self._handle_local_llm_start()
        elif msg_type == "local_llm_suggested_models":
            await self._handle_local_llm_suggested_models()
        elif msg_type == "local_llm_pull_model":
            model = data.get("model", "")
            base_url = data.get("baseUrl")
            await self._handle_local_llm_pull_model(model, base_url)

        elif msg_type == "agent_app_list":
            await self._handle_agent_app_list()

        elif msg_type == "agent_app_framework_request":
            await self._handle_framework_request(data, ws)

        elif msg_type == "agent_app_framework_lifecycle":
            await self._handle_framework_app_lifecycle(data, ws)

        # Update operations
        elif msg_type == "check_update":
            await self._handle_check_update()

        elif msg_type == "do_update":
            # It waits for running chats: never in this message lane.
            self._update_task = asyncio.create_task(self._handle_do_update())

        elif msg_type == "update_now":
            self._handle_update_choice(now=True)

        elif msg_type == "update_cancel":
            self._handle_update_choice(now=False)

    async def _handle_check_update(self) -> None:
        """Check if a CraftBot update is available."""
        from app.updater import check_for_update

        try:
            status = await check_for_update()
            await self._broadcast(
                {
                    "type": "update_check_result",
                    "data": {
                        "updateAvailable": status.available,
                        "currentVersion": status.current,
                        "latestVersion": status.latest,
                        # Set only when the checkout is off the main update
                        # channel, so the UI can say why rather than showing
                        # a meaningless version comparison.
                        "branch": status.branch,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "update_check_result",
                    "data": {
                        "updateAvailable": False,
                        "currentVersion": "",
                        "latestVersion": "",
                        "branch": None,
                        "error": str(e),
                    },
                }
            )

    async def _handle_do_update(self) -> None:
        """Perform CraftBot update and restart."""
        from app.updater import UpdateCancelled, perform_update

        async def progress(msg: str) -> None:
            await self._broadcast(
                {
                    "type": "update_progress",
                    "data": {"message": msg},
                }
            )

        try:
            await perform_update(progress, **self._controller.update_hooks())
        except UpdateCancelled:
            pass
        except Exception as e:
            logger.error(f"[UPDATE] Not started: {e}", exc_info=True)
            await progress(tui("update_failed"))

    @staticmethod
    def _handle_update_choice(*, now: bool) -> None:
        """While an update waits for running chats: start it now, or cancel."""
        from app.updater import current_update

        update = current_update()
        if update is not None:
            if now:
                update.start_now()
            else:
                update.cancel()

    def _broadcast_update_state(self) -> None:
        from app.updater import update_state

        asyncio.get_running_loop().create_task(
            self._broadcast({"type": "update_state", "data": update_state()})
        )

    async def _report_update(self) -> None:
        """Tell the user, in the main chat, how the last update ended."""
        from app.onboarding import onboarding_manager
        from app.updater import take_update_result

        result = await asyncio.to_thread(take_update_result)
        if result is None:
            return
        done = result.get("status") == "updated"
        await self._display_chat_message(
            onboarding_manager.state.agent_name or "Agent",
            tui(
                "update_done" if done else "update_rolled_back",
                version=result.get("version"),
            ),
            "agent",
        )

    async def _handle_usage_stats_get(self, ws) -> None:
        """Settings > Data & Statistics: uptime and LLM usage per period,
        to the asking tab only (it polls while the tab is open)."""
        from app.ui_layer.settings.usage_stats import get_usage_stats

        uptime = time.monotonic() - self._started_at if self._started_at else 0.0
        try:
            data = await asyncio.to_thread(get_usage_stats, uptime)
        except Exception as e:
            logger.warning(f"[BROWSER ADAPTER] Usage statistics unavailable: {e}")
            return
        await self._send_to(ws, {"type": "usage_stats_get", "data": data})

    # -------------------------------------------------------------------------
    # Onboarding Handlers
    # -------------------------------------------------------------------------

    def _get_onboarding_controller(self) -> "OnboardingFlowController":
        """Get or create the onboarding flow controller."""
        if not hasattr(self, "_onboarding_controller"):
            self._onboarding_controller = OnboardingFlowController(self._controller)
        return self._onboarding_controller

    async def _handle_onboarding_step_get(self) -> None:
        """Get current onboarding step info."""
        try:
            controller = self._get_onboarding_controller()

            if not controller.needs_hard_onboarding:
                await self._broadcast(
                    {
                        "type": "onboarding_step",
                        "data": {
                            "success": True,
                            "completed": True,
                        },
                    }
                )
                return

            await self._broadcast(
                {
                    "type": "onboarding_step",
                    "data": {
                        "success": True,
                        "completed": False,
                        "step": self._onboarding_step_payload(controller),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[ONBOARDING] Error getting step: {e}")
            await self._broadcast(
                {
                    "type": "onboarding_step",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    def _onboarding_step_payload(
        self, controller: "OnboardingFlowController"
    ) -> Dict[str, Any]:
        """The current onboarding step as the wizard renders it."""
        step = controller.get_current_step()
        return {
            "name": step.name,
            "title": step.title,
            "description": step.description,
            "required": step.required,
            "index": controller.current_step_index,
            "total": controller.total_steps,
            "options": [
                {
                    "value": opt.value,
                    "label": opt.label,
                    "description": opt.description,
                    "default": opt.default,
                    "icon": opt.icon,
                    "requires_setup": opt.requires_setup,
                    "recommended": opt.recommended,
                }
                for opt in controller.get_step_options()
            ],
            "default": controller.get_step_default(),
            "provider": getattr(step, "provider", None),
            # The priority step's goal: its options are that goal's priorities.
            "goal": getattr(step, "goal", None),
            **self._step_subscription_meta(step),
            "form_fields": self._get_step_form_fields(step),
        }

    async def _broadcast_onboarding_complete(
        self, agent_bundle: Optional[Dict[str, Any]] = None
    ) -> None:
        """Tell the wizard the setup is done, then forget its controller.

        ``agent_bundle`` reports the bundle the optional setup chose
        (``{"slug", "installed"}``), so the wizard can say when it could not
        be installed.
        """
        from app.onboarding import onboarding_manager

        await self._broadcast(
            {
                "type": "onboarding_complete",
                "data": {
                    "success": True,
                    "agentName": onboarding_manager.state.agent_name or "Agent",
                    "agentBundle": agent_bundle,
                },
            }
        )
        if hasattr(self, "_onboarding_controller"):
            delattr(self, "_onboarding_controller")

    async def _install_onboarding_bundle(self, slug: str) -> Dict[str, Any]:
        """Install the agent bundle the optional setup chose, before launch.

        Runs before the setup is marked complete, so the agent's first run
        already has the bundle's persona and skills. A failure never blocks
        the launch: the agent starts with its default setup.
        """
        from app.onboarding import agent_bundles

        result = await asyncio.to_thread(agent_bundles.install_bundle, slug)
        if result.get("success"):
            await self._install_profile_packages(result)
        return {"slug": slug, "installed": bool(result.get("success"))}

    async def _install_profile_packages(self, result: Dict[str, Any]) -> None:
        """Install the Agent Apps an imported profile carries, in the background.

        Packages install alongside existing apps through upstream. Importing a
        profile never restores task grants or data.
        """
        jobs = []
        package_errors = []
        for package in result.pop("framework_packages", []):
            try:
                job = await self._framework_host.start_install(
                    package, uuid.uuid4().hex
                )
                jobs.append(job["id"])
            except Exception as error:
                package_errors.append({"package": package, "error": str(error)})
        result["framework_install_jobs"] = jobs
        result["framework_install_errors"] = package_errors
        if jobs or package_errors:
            result["framework_install_message"] = (
                "Profile imported. App installations run in the background. Successfully installed apps appear under Agent App."
            )

    @staticmethod
    def _step_subscription_meta(step) -> Dict[str, Any]:
        """Subscription-OAuth hints for a step (empty for non-api_key steps).

        Lets the onboarding UI render a 'Sign in with ChatGPT/Grok' button next
        to the API-key field for providers that support subscription auth, the
        same capability the Settings model panel exposes.
        """
        supports = getattr(step, "supports_subscription_oauth", None)
        if callable(supports) and supports():
            return {
                "supports_subscription_oauth": True,
                "subscription_label": step.subscription_label(),
            }
        return {"supports_subscription_oauth": False, "subscription_label": ""}

    @staticmethod
    def _get_step_form_fields(step) -> Optional[list]:
        """Extract form field definitions from a step, if it supports them."""
        form_fields = getattr(step, "get_form_fields", lambda: [])()
        if not form_fields:
            return None
        return [
            {
                "name": f.name,
                "label": f.label,
                "field_type": f.field_type,
                "options": [
                    {
                        "value": o.value,
                        "label": o.label,
                        "description": o.description,
                        "default": o.default,
                    }
                    for o in f.options
                ],
                "default": f.default,
                "placeholder": f.placeholder,
            }
            for f in form_fields
        ]

    async def _handle_onboarding_step_submit(self, value: Any) -> None:
        """Submit a value for the current onboarding step."""
        try:
            controller = self._get_onboarding_controller()

            # Validate the value
            is_valid, error = controller.validate_step_value(value)

            if not is_valid:
                await self._broadcast(
                    {
                        "type": "onboarding_submit",
                        "data": {
                            "success": False,
                            "error": error or "Invalid value",
                            "index": controller.current_step_index,
                        },
                    }
                )
                return

            # For API key step, test the connection before proceeding
            step = controller.get_current_step()
            if step.name == "api_key":
                provider = controller.get_collected_data().get("provider", "openai")
                if provider == "remote":
                    # Test Ollama connection with the submitted URL
                    ollama_url = (value or "http://localhost:11434").strip()
                    from app.ui_layer.local_llm_setup import test_ollama_connection_sync

                    test_result = await asyncio.to_thread(
                        test_ollama_connection_sync, ollama_url
                    )
                    if not test_result.get("success"):
                        err = test_result.get("error", "Cannot reach Ollama")
                        await self._broadcast(
                            {
                                "type": "onboarding_submit",
                                "data": {
                                    "success": False,
                                    "error": f"Ollama connection failed: {err}",
                                    "index": controller.current_step_index,
                                },
                            }
                        )
                        return
                    # Normalise the value to the URL that actually worked
                    value = ollama_url
                elif value:
                    from app.models import MODEL_REGISTRY, InterfaceType
                    from app.onboarding.interfaces.steps import ApiKeyStep

                    # For proxied providers, value is a dict {api_key, via, or_model?}.
                    # via='direct' → test the provider's own endpoint.
                    # via='openrouter' → test via OpenRouter proxy.
                    if provider in ApiKeyStep.OPENROUTER_PROXIED:
                        if isinstance(value, dict):
                            actual_key = value.get("api_key", "")
                            via = value.get("via", "openrouter")
                            or_model = value.get("or_model", "")
                        else:
                            actual_key = value
                            via = "direct"
                            or_model = ""

                        if via == "openrouter":
                            if not or_model:
                                from agent_core.core.models.factory import (
                                    _OR_MODEL_MAP,
                                    _to_openrouter_slug,
                                )

                                native_model = MODEL_REGISTRY.get(provider, {}).get(
                                    InterfaceType.LLM, ""
                                )
                                or_model = _OR_MODEL_MAP.get(provider, {}).get(
                                    native_model
                                ) or _to_openrouter_slug(provider, native_model)
                            test_result = await asyncio.to_thread(
                                test_connection,
                                provider="openrouter",
                                api_key=actual_key,
                                model=or_model,
                            )
                        else:
                            # Direct API test
                            native_model = MODEL_REGISTRY.get(provider, {}).get(
                                InterfaceType.LLM
                            )
                            test_result = await asyncio.to_thread(
                                test_connection,
                                provider=provider,
                                api_key=actual_key,
                                model=native_model,
                            )
                        # Store via + resolved or_model so _complete() knows how to save
                        value = {
                            "api_key": actual_key,
                            "via": via,
                            "or_model": or_model,
                        }
                    else:
                        actual_key = (
                            value
                            if isinstance(value, str)
                            else value.get("api_key", "")
                        )
                        default_model = MODEL_REGISTRY.get(provider, {}).get(
                            InterfaceType.LLM
                        )
                        test_result = await asyncio.to_thread(
                            test_connection,
                            provider=provider,
                            api_key=actual_key,
                            model=default_model,
                        )
                    if not test_result.get("success"):
                        error_msg = (
                            test_result.get("error")
                            or test_result.get("message")
                            or "Connection test failed"
                        )
                        await self._broadcast(
                            {
                                "type": "onboarding_submit",
                                "data": {
                                    "success": False,
                                    "error": error_msg,
                                    "index": controller.current_step_index,
                                },
                            }
                        )
                        return

            # Submit the value
            controller.submit_step_value(value)

            # The optional setup chose an agent bundle: install it before the
            # setup completes, so the agent's first run already has it.
            agent_bundle = None
            if step.name == "bundle":
                from app.onboarding import agent_bundles

                if value in agent_bundles.bundles():
                    agent_bundle = await self._install_onboarding_bundle(value)

            # Move to next step
            has_more = controller.next_step()

            if not has_more:
                # Onboarding complete - controller._complete() already called
                await self._broadcast_onboarding_complete(agent_bundle)
            else:
                await self._broadcast(
                    {
                        "type": "onboarding_submit",
                        "data": {
                            "success": True,
                            "nextStep": self._onboarding_step_payload(controller),
                        },
                    }
                )
        except Exception as e:
            logger.error(f"[ONBOARDING] Error submitting step: {e}")
            await self._broadcast(
                {
                    "type": "onboarding_submit",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_onboarding_skip(self) -> None:
        """Skip the current optional onboarding step."""
        try:
            controller = self._get_onboarding_controller()

            # Check if step is required before trying to skip
            step = controller.get_current_step()
            if step.required:
                await self._broadcast(
                    {
                        "type": "onboarding_skip",
                        "data": {
                            "success": False,
                            "error": tui("onboarding_step_required"),
                        },
                    }
                )
                return

            # Skip the step (advances to next or completes)
            controller.skip_step()

            # Check if onboarding is complete after skip
            if controller.is_complete:
                await self._broadcast_onboarding_complete()
            else:
                await self._broadcast(
                    {
                        "type": "onboarding_skip",
                        "data": {
                            "success": True,
                            "nextStep": self._onboarding_step_payload(controller),
                        },
                    }
                )
        except Exception as e:
            logger.error(f"[ONBOARDING] Error skipping step: {e}")
            await self._broadcast(
                {
                    "type": "onboarding_skip",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_onboarding_back(self) -> None:
        """Go back to the previous onboarding step."""
        try:
            controller = self._get_onboarding_controller()

            if not controller.previous_step():
                await self._broadcast(
                    {
                        "type": "onboarding_back",
                        "data": {
                            "success": False,
                            "error": tui("onboarding_at_first_step"),
                        },
                    }
                )
                return

            # Send previous step info
            await self._broadcast(
                {
                    "type": "onboarding_back",
                    "data": {
                        "success": True,
                        "step": self._onboarding_step_payload(controller),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[ONBOARDING] Error going back: {e}")
            await self._broadcast(
                {
                    "type": "onboarding_back",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    # ── Local LLM (Ollama) handlers ──────────────────────────────────────────

    async def _handle_local_llm_check(self) -> None:
        """Return Ollama installation and runtime status."""
        try:
            from app.ui_layer.local_llm_setup import get_ollama_status

            status = await asyncio.to_thread(get_ollama_status)
            await self._broadcast(
                {
                    "type": "local_llm_check",
                    "data": {"success": True, **status},
                }
            )
        except Exception as e:
            logger.error(f"[LOCAL_LLM] Error checking status: {e}")
            await self._broadcast(
                {
                    "type": "local_llm_check",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_local_llm_test(self, url: str) -> None:
        """Test an HTTP connection to a running Ollama instance."""
        try:
            from app.ui_layer.local_llm_setup import test_ollama_connection_sync

            result = await asyncio.to_thread(test_ollama_connection_sync, url)
            await self._broadcast(
                {
                    "type": "local_llm_test",
                    "data": result,
                }
            )
        except Exception as e:
            logger.error(f"[LOCAL_LLM] Error testing connection: {e}")
            await self._broadcast(
                {
                    "type": "local_llm_test",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_local_llm_install(self) -> None:
        """Install Ollama, streaming progress back to the client."""

        async def progress_callback(msg: str) -> None:
            await self._broadcast(
                {
                    "type": "local_llm_install_progress",
                    "data": {"message": msg},
                }
            )

        try:
            from app.ui_layer.local_llm_setup import install_ollama

            result = await install_ollama(progress_callback)
            await self._broadcast(
                {
                    "type": "local_llm_install",
                    "data": result,
                }
            )
        except Exception as e:
            logger.error(f"[LOCAL_LLM] Error installing: {e}")
            await self._broadcast(
                {
                    "type": "local_llm_install",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_local_llm_start(self) -> None:
        """Start the Ollama server."""
        try:
            from app.ui_layer.local_llm_setup import start_ollama

            result = await start_ollama()
            await self._broadcast(
                {
                    "type": "local_llm_start",
                    "data": result,
                }
            )
        except Exception as e:
            logger.error(f"[LOCAL_LLM] Error starting Ollama: {e}")
            await self._broadcast(
                {
                    "type": "local_llm_start",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_local_llm_suggested_models(self) -> None:
        """Return the list of suggested Ollama models."""
        from app.ui_layer.local_llm_setup import SUGGESTED_MODELS

        await self._broadcast(
            {
                "type": "local_llm_suggested_models",
                "data": {"models": SUGGESTED_MODELS},
            }
        )

    async def _handle_local_llm_pull_model(
        self, model: str, base_url: str | None = None
    ) -> None:
        """Pull an Ollama model, streaming progress back to the client."""
        if not model:
            await self._broadcast(
                {
                    "type": "local_llm_pull_model",
                    "data": {
                        "success": False,
                        "error": tui("model_no_model_specified"),
                    },
                }
            )
            return

        # Resolve base URL: explicit param > stored settings > default
        if not base_url:
            try:
                from app.ui_layer.settings.model_settings import get_model_settings

                settings_data = await asyncio.to_thread(get_model_settings)
                base_url = settings_data.get("base_urls", {}).get("remote")
            except Exception:
                pass

        async def progress_callback(data: dict) -> None:
            await self._broadcast(
                {
                    "type": "local_llm_pull_progress",
                    "data": data,
                }
            )

        try:
            from app.ui_layer.local_llm_setup import pull_ollama_model

            result = await pull_ollama_model(
                model, progress_callback, base_url=base_url
            )
            await self._broadcast(
                {
                    "type": "local_llm_pull_model",
                    "data": result,
                }
            )
        except Exception as e:
            logger.error(f"[LOCAL_LLM] Error pulling model {model}: {e}")
            await self._broadcast(
                {
                    "type": "local_llm_pull_model",
                    "data": {"success": False, "error": str(e)},
                }
            )

    # -------------------------------------------------------------------------
    # Agent App Handlers
    # -------------------------------------------------------------------------

    async def _handle_agent_app_list(self) -> None:
        self._schedule_framework_app_list()

    async def _framework_changed(self) -> None:
        await self._handle_agent_app_list()
        await self._handle_session_list()

    async def _handle_framework_request(self, data: Dict[str, Any], ws) -> None:
        try:
            if data.get("operation") == "phone_view":
                result = await self._phone_app_view(data, ws)
            else:
                result = await self._framework_host.request(data)
            response = {"status": "success", "result": result}
        except Exception as exc:
            response = {"status": "error", "message": str(exc)}
        await self._send_to(
            ws,
            {
                "type": "agent_app_framework_response",
                "data": {"requestId": data.get("requestId"), **response},
            },
        )

    async def _phone_app_view(self, data: Dict[str, Any], ws) -> Dict[str, Any]:
        """Where the phone that asks opens an app (app/phone/apps.py)."""
        phone = self._phone_clients.get(ws)
        if phone is None:
            raise ValueError("Only a connected phone opens an app this way.")
        path, app_id = str(data.get("path") or ""), str(data.get("appId") or "")
        try:
            url = await self._phone.apps.address(
                self._framework_host,
                path,
                app_id,
                phone,
                open_it=data.get("open") is True,
            )
        except Exception as exc:
            logger.warning(f"[PHONE] {app_id} did not open on a phone: {exc!r}")
            raise
        return {"url": url}

    async def _handle_framework_app_lifecycle(self, data: Dict[str, Any], ws) -> None:
        from app.agent_app.framework import change_app_state

        if self.client_channel(ws) is None:
            return
        fields = {
            name: data.get(name) for name in ("requestId", "path", "appId", "operation")
        }
        if any(not isinstance(value, str) or not value for value in fields.values()):
            return
        if len(fields["requestId"]) > 128 or fields["operation"] not in (
            "start",
            "stop",
        ):
            return
        pending = self._framework_lifecycle_pending
        path = fields["path"]
        if path in pending:
            # A second tab joins the in-flight operation, never queues a hidden
            # Stop behind Start or accidentally starts a second instance.
            self.send_only_to(
                ws,
                {
                    "type": "agent_app_framework_lifecycle",
                    "data": {
                        **pending[path],
                        "message": "An operation is already in progress. Wait for it to finish before sending another command.",
                    },
                },
            )
            return
        pending[path] = {**fields, "status": "running"}
        await self._broadcast(
            {"type": "agent_app_framework_lifecycle", "data": pending[path]}
        )
        try:
            try:
                result = await change_app_state(
                    path,
                    fields["appId"],
                    fields["operation"],
                    reason="owner, from the UI",
                )
            except Exception as exc:
                result = {"status": "error", "code": "uncertain", "message": str(exc)}
            snapshot = result.pop("registry", None)
            version = result.pop("registry_version", None)
            if snapshot is not None:
                await self._publish_framework_app_list(snapshot, version)
            else:
                await self._refresh_framework_app_list()
            await self._broadcast(
                {"type": "agent_app_framework_lifecycle", "data": {**fields, **result}}
            )
        finally:
            pending.pop(path, None)

    def _schedule_framework_app_list(self) -> None:
        """Coalesce concurrent clients/refreshes into one framework query."""
        task = self._framework_app_list_task
        if task is None or task.done():
            self._framework_app_list_task = asyncio.create_task(
                self._refresh_framework_app_list()
            )
        else:
            # A mutation may have landed after the running read started.
            self._framework_app_list_dirty = True

    async def _refresh_framework_app_list(self) -> None:
        from app.agent_app.framework import list_apps, registry_observation

        while True:
            self._framework_app_list_dirty = False
            version = registry_observation()
            await self._broadcast(
                {"type": "agent_app_framework_list", "data": {"status": "loading"}}
            )
            try:
                result = await list_apps()
            except Exception as exc:
                result = {"status": "error", "message": str(exc)}
            if version < getattr(self, "_framework_app_list_version", 0):
                # A newly connected tab may have joined this obsolete read after
                # the newer snapshot was broadcast. Give it a fresh observation.
                continue
            # Publish registry identity and status as one coherent snapshot.
            await self._publish_framework_app_list(result, version)
            if self._framework_app_list_dirty:
                continue
            return

    async def _publish_framework_app_list(self, result: dict, version: int) -> None:
        # A pre-command probe must not overwrite the post-command snapshot when
        # it finishes late. This orders observations, not app/process state.
        if version < getattr(self, "_framework_app_list_version", 0):
            return
        self._framework_app_list_version = version
        if result.get("status") == "success":
            # The thumbnail route serves only folders of registered apps.
            self._framework_app_folders = {
                (row["path"], row["id"])
                for row in result["data"]["apps"]
                if isinstance(row.get("path"), str) and isinstance(row.get("id"), str)
            }
        host = getattr(self, "_framework_host", None)
        if result.get("status") == "success" and host is not None:
            # Theme choices belong to this CraftBot profile, not app manifests.
            preferences = {
                (a["path"], a["appId"]): a.get("uiTheme")
                for a in (await host.snapshot())["attachments"]
            }
            # CraftBot frames each app through its own relay
            # (framework_view_relay). An app without one is framed at its own
            # address. The terminal edition frames nothing.
            from app import edition

            views = {}
            if not edition.is_terminal():
                try:
                    views = await host.views.sync(result["data"]["apps"])
                except Exception as error:
                    logger.warning(f"[AGENT_APP:VIEW] Relays unavailable: {error}")
            phone = getattr(self, "_phone", None)
            if phone is not None:
                await phone.apps.sync(result["data"]["apps"])
            if version < self._framework_app_list_version:
                return
            apps = [
                {
                    **row,
                    "uiTheme": preferences.get((row["path"], row["id"])),
                    "viewUrl": views.get((row["path"], row["id"])),
                }
                for row in result["data"]["apps"]
            ]
            aliases = {}
            for receipt in host.store.all("migration"):
                if receipt.get("phase") == "complete" and any(
                    row["path"] == receipt["target"] and row["id"] == receipt["appId"]
                    for row in result["data"]["apps"]
                ):
                    aliases[receipt["legacyId"]] = "framework:" + json.dumps(
                        [receipt["target"], receipt["appId"]],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                else:
                    aliases.pop(receipt["legacyId"], None)
            result = {
                **result,
                "data": {**result["data"], "apps": apps, "aliases": aliases},
            }
        await self._broadcast({"type": "agent_app_framework_list", "data": result})
        if result.get("status") == "success":
            # Running apps get a fresh screenshot when theirs is missing, stale,
            # or older than their latest change; a new one republishes the list.
            from app.agent_app import thumbnails

            thumbnails.keep_current(
                result["data"]["apps"], republish=self._schedule_framework_app_list
            )

    async def _agent_app_stage_handler(self, request: "web.Request") -> "web.Response":
        """Stage a reference file (sketch/screenshot/doc) for a NEW Agent App.

        Saves under agent_app/_staging/refs/ and returns {"path": ...}. The
        create flow moves staged files into the project's reference/ dir.
        """
        from aiohttp import web

        try:
            reader = await request.multipart()
            saved = None
            async for part in reader:
                if part.name == "file":
                    filename = Path(part.filename or "reference.bin").name
                    staging = (
                        Path(AGENT_WORKSPACE_ROOT) / "agent_app" / "_staging" / "refs"
                    )
                    staging.mkdir(parents=True, exist_ok=True)
                    target = staging / filename
                    i = 1
                    while target.exists():
                        target = (
                            staging
                            / f"{target.stem.split('__')[0]}__{i}{target.suffix}"
                        )
                        i += 1
                    with open(target, "wb") as f:
                        while True:
                            chunk = await part.read_chunk()
                            if not chunk:
                                break
                            f.write(chunk)
                    saved = str(target)
            if saved is None:
                return web.json_response({"error": "no file"}, status=400)
            return web.json_response({"path": saved})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _agent_app_thumbnail_handler(
        self, request: "web.Request"
    ) -> "web.Response":
        """Serve a registered Agent App's ``thumbnail.png`` (its screenshot).

        Only the exact (path, id) pairs of the last registry listing are served,
        and only that one file name, so the route cannot read anything else.
        The URL carries the file's mtime, so the response can be cached for good.
        """
        from aiohttp import web

        path = request.query.get("path", "")
        app_id = request.query.get("id", "")
        if (path, app_id) not in getattr(self, "_framework_app_folders", set()):
            raise web.HTTPNotFound()
        target = Path(path) / "thumbnail.png"
        if not await asyncio.to_thread(target.is_file):
            raise web.HTTPNotFound()
        return web.FileResponse(
            target,
            headers={
                "Content-Type": "image/png",
                "Cache-Control": "private, max-age=31536000, immutable",
            },
        )

    async def _agent_app_import_handler(self, request: "web.Request") -> "web.Response":
        """HTTP handler: stage a ZIP file upload and return the temp path.

        The frontend then inspects and installs it through the existing CLI.
        """
        from aiohttp import web

        zip_path = None
        try:
            import tempfile

            reader = await request.multipart()
            name = ""

            async for part in reader:
                if part.name == "name":
                    name = (await part.read()).decode("utf-8")
                elif part.name == "file":
                    # Save uploaded file to a staging location
                    staging_dir = Path(AGENT_WORKSPACE_ROOT) / "agent_app" / "_staging"
                    staging_dir.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(
                        suffix=".zip",
                        prefix="import_",
                        dir=str(staging_dir),
                        delete=False,
                    ) as tmp:
                        zip_path = tmp.name
                        size = 0
                        while True:
                            chunk = await part.read_chunk()
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > 512 * 1024 * 1024:
                                raise ValueError(
                                    "Agent-App packages must be 512 MiB or smaller. Export without dependencies, build output or local data."
                                )
                            tmp.write(chunk)

            if not zip_path:
                return web.json_response({"error": tui("agentapp_no_zip")}, status=400)

            return web.json_response(
                {
                    "success": True,
                    "path": zip_path,
                    "name": name,
                }
            )
        except ValueError as e:
            if zip_path:
                Path(zip_path).unlink(missing_ok=True)
            return web.json_response({"error": str(e)}, status=413)
        except Exception as e:
            if zip_path:
                Path(zip_path).unlink(missing_ok=True)
            logger.error(f"[AGENT_APP] Upload staging error: {e}")
            return web.json_response({"error": str(e)}, status=500)

    async def _workspace_upload_handler(self, request: "web.Request") -> "web.Response":
        """HTTP handler: stream-upload a file directly into the workspace.

        Accepts multipart/form-data with a single 'file' field.
        The target path is passed as the 'path' query parameter.
        """
        from aiohttp import web

        try:
            file_path = request.rel_url.query.get("path", "").strip()
            if not file_path:
                return web.json_response(
                    {"success": False, "error": "Missing 'path' query parameter"},
                    status=400,
                )

            target = self._validate_path(file_path)
            target.parent.mkdir(parents=True, exist_ok=True)

            reader = await request.multipart()
            written = False
            async for part in reader:
                if part.name == "file":
                    with open(target, "wb") as f:
                        while True:
                            chunk = await part.read_chunk()
                            if not chunk:
                                break
                            f.write(chunk)
                    written = True
                    break

            if not written:
                return web.json_response(
                    {"success": False, "error": "No file field in request"},
                    status=400,
                )

            file_info = self._get_file_info(target)

            await self._broadcast(
                {
                    "type": "file_upload",
                    "data": {
                        "path": file_path,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )

            return web.json_response(
                {"success": True, "path": file_path, "fileInfo": file_info}
            )
        except ValueError as e:
            return web.json_response({"success": False, "error": str(e)}, status=400)
        except Exception as e:
            logger.error(f"[WORKSPACE] Upload error: {e}")
            return web.json_response({"success": False, "error": str(e)}, status=500)

    async def _chat_attachment_upload_handler(
        self, request: "web.Request"
    ) -> "web.Response":
        """HTTP handler: stream-upload a chat attachment into workspace/download/.

        Accepts multipart/form-data with a single 'file' field.
        Pass 'name' and 'type' as query parameters.
        """
        import uuid
        from aiohttp import web

        try:
            # A display name, never a path: keep only the final component, or
            # "../../x" walks out of download/ (Windows collapses ".." without
            # the intermediate directory existing).
            name = Path(
                request.rel_url.query.get("name", "").strip().replace("\\", "/")
            ).name
            if name in ("", ".", ".."):
                name = "attachment"
            file_type = (
                request.rel_url.query.get("type", "application/octet-stream").strip()
                or "application/octet-stream"
            )

            download_dir = Path(AGENT_WORKSPACE_ROOT) / "download"
            download_dir.mkdir(parents=True, exist_ok=True)

            unique_name = f"{uuid.uuid4().hex[:8]}_{name}"
            file_path = download_dir / unique_name
            relative_path = f"download/{unique_name}"

            reader = await request.multipart()
            size = 0
            written = False
            async for part in reader:
                if part.name == "file":
                    with open(file_path, "wb") as f:
                        while True:
                            chunk = await part.read_chunk()
                            if not chunk:
                                break
                            f.write(chunk)
                            size += len(chunk)
                    written = True
                    break

            if not written:
                return web.json_response(
                    {"success": False, "error": "No file field in request"},
                    status=400,
                )

            return web.json_response(
                {
                    "success": True,
                    "serverPath": relative_path,
                    "url": f"/api/workspace/{relative_path}",
                    "name": name,
                    "size": size,
                    "type": file_type,
                }
            )
        except Exception as e:
            logger.error(f"[CHAT ATTACHMENT] Upload error: {e}")
            return web.json_response({"success": False, "error": str(e)}, status=500)

    # ─────────────────────────────────────────────────────────────────────
    # Agent profile bundle (.craftbot) — export / inspect / import
    # ─────────────────────────────────────────────────────────────────────

    async def _profile_export_handler(self, request: "web.Request") -> "web.Response":
        """Build a .craftbot bundle of the current agent and return it."""
        from aiohttp import web
        from app.ui_layer.settings.profile_bundle import export_profile
        import shutil

        description = request.query.get("description", "")
        try:
            result = await asyncio.to_thread(export_profile, description=description)
        except Exception as exc:
            logger.error(f"[PROFILE_BUNDLE] Export failed: {exc}", exc_info=True)
            return web.json_response({"error": str(exc)}, status=500)

        if not result.get("success"):
            return web.json_response(
                {"error": result.get("error", "Export failed")}, status=500
            )

        bundle_path = Path(result["path"])
        filename = result["filename"]

        def _take_bundle() -> bytes:
            try:
                return bundle_path.read_bytes()
            finally:
                # Clean up the temp file + its parent dir immediately. Bundles are
                # small enough (no node_modules) to hold in memory briefly.
                shutil.rmtree(bundle_path.parent, ignore_errors=True)

        payload = await asyncio.to_thread(_take_bundle)

        return web.Response(
            body=payload,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(payload)),
            },
        )

    async def _stage_uploaded_bundle(self, request: "web.Request") -> Optional[str]:
        """Read the multipart upload and save the bundle to a temp file."""
        import tempfile

        reader = await request.multipart()
        bundle_path: Optional[str] = None
        async for part in reader:
            if part.name == "file":
                tmp = tempfile.NamedTemporaryFile(
                    suffix=".craftbot",
                    prefix="craftbot_profile_in_",
                    delete=False,
                )
                while True:
                    chunk = await part.read_chunk()
                    if not chunk:
                        break
                    tmp.write(chunk)
                tmp.close()
                bundle_path = tmp.name
        return bundle_path

    async def _profile_inspect_handler(self, request: "web.Request") -> "web.Response":
        """Read a bundle's manifest so the frontend can render a preview modal."""
        from aiohttp import web
        from app.ui_layer.settings.profile_bundle import inspect_bundle

        bundle_path = None
        try:
            bundle_path = await self._stage_uploaded_bundle(request)
            if not bundle_path:
                return web.json_response(
                    {"error": tui("agentapp_no_bundle")}, status=400
                )
            result = await asyncio.to_thread(inspect_bundle, bundle_path)
            # Read bytes into memory and delete the temp file immediately so a
            # cancelled import (user closes modal) never leaks a file to %TEMP%.
            bundle_bytes = await asyncio.to_thread(Path(bundle_path).read_bytes)
            token = str(uuid.uuid4())
            self._staged_bundles[token] = bundle_bytes
            result["bundle_token"] = token
            return web.json_response(result)
        except Exception as exc:
            logger.error(f"[PROFILE_BUNDLE] Inspect failed: {exc}", exc_info=True)
            return web.json_response({"error": str(exc)}, status=500)
        finally:
            if bundle_path:
                try:
                    Path(bundle_path).unlink(missing_ok=True)
                except Exception:
                    pass

    async def _profile_import_handler(self, request: "web.Request") -> "web.Response":
        """Apply a previously-inspected bundle to the agent."""
        from aiohttp import web
        from app.ui_layer.settings.profile_bundle import import_profile

        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        token = payload.get("bundle_token") or ""
        mode = payload.get("mode", "replace")
        if not token:
            return web.json_response({"error": "bundle_token is required"}, status=400)

        bundle_bytes = self._staged_bundles.get(token)
        if bundle_bytes is None:
            return web.json_response(
                {"error": "bundle_token not found or already used"}, status=400
            )

        import tempfile

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                suffix=".craftbot",
                prefix="craftbot_profile_in_",
                delete=False,
            ) as tmp:
                tmp.write(bundle_bytes)
                tmp_path = tmp.name

            result = import_profile(
                tmp_path,
                mode=mode,
            )
            if result.get("success"):
                await self._install_profile_packages(result)
        except Exception as exc:
            logger.error(f"[PROFILE_BUNDLE] Import failed: {exc}", exc_info=True)
            return web.json_response({"error": str(exc)}, status=500)
        finally:
            self._staged_bundles.pop(token, None)
            if tmp_path:
                try:
                    Path(tmp_path).unlink(missing_ok=True)
                except Exception:
                    pass

        return web.json_response(result)

    async def _handle_option_click(self, value: str, message_id: str) -> None:
        """Record which option button of a chat message the user clicked."""
        try:
            # Mark the option as selected in storage and in-memory
            if self._chat and message_id:
                if self._chat._storage:
                    try:
                        await self._chat.run_storage(
                            self._chat._storage.update_option_selected,
                            message_id,
                            value,
                        )
                    except Exception:
                        pass
                # Update in-memory message so refreshes reflect the selection
                for m in self._chat._messages:
                    if m.message_id == message_id:
                        m.option_selected = value
                        break
        except Exception as e:
            logger.error(
                f"[OPTION_CLICK] Error handling option click: {e}", exc_info=True
            )

    async def _handle_question_response(
        self, session_id: str, message_id: str, answers
    ) -> None:
        """The user answered an open set of agent questions: one answer (or
        skip) per question, sent together from the question card.

        Records the answers while the set is still open (a repeated or late
        submit changes nothing), shows them on every client, then hands them
        to the agent as one user message, so the normal trigger queue/merge
        behavior applies.
        """
        from app.chat_questions import checked_answers

        storage = self._chat._storage if self._chat else None
        if storage is None or not message_id:
            return

        def _record() -> tuple:
            stored = storage.get_message_by_id(session_id, message_id)
            if stored is None or not stored.questions:
                return None, None
            checked = checked_answers(stored.questions, answers)
            if checked is None:
                return stored, None
            response = {"answers": checked}
            if not storage.record_question_response(message_id, response):
                # Answered or closed already: the set keeps what it has.
                return storage.get_message_by_id(session_id, message_id), None
            return stored, response

        try:
            stored, response = await self._chat.run_storage(_record)
            if stored is None:
                return
            if response is None:
                logger.warning(
                    f"[QUESTION_RESPONSE] Answers for {message_id} not recorded "
                    "(the set is no longer open, or the answers do not fit it)"
                )
                # Show every client what the set actually holds.
                if stored.question_response:
                    await self._close_question(
                        session_id, message_id, stored.question_response
                    )
                return
            await self._close_question(session_id, message_id, response)
            await self._controller.submit_question_answer(
                stored.questions,
                response["answers"],
                session_id,
                adapter_id=self._adapter_id,
            )
        except Exception as e:
            logger.error(
                f"[QUESTION_RESPONSE] Error handling question response: {e}",
                exc_info=True,
            )

    async def _close_open_questions(self, session_id: str, agent_message: str) -> str:
        """A message from the chat input closes the session's open question
        sets: the user wrote instead of answering. Their cards turn inactive
        on every client. Returns the agent-facing copy of `agent_message`,
        which names the closed questions when there were any.
        """
        storage = self._chat._storage if self._chat else None
        if storage is None:
            return agent_message

        def _close() -> list:
            # Read and record in one storage-worker call.
            closed = []
            for message_id, questions in storage.get_open_question_sets(session_id):
                response = {"answers": [None] * len(questions), "closed": True}
                if storage.record_question_response(message_id, response):
                    closed.append((message_id, questions, response))
            return closed

        try:
            closed = await self._chat.run_storage(_close)
        except Exception:
            logger.warning(
                "[QUESTION_RESPONSE] Failed to close open questions", exc_info=True
            )
            return agent_message
        for message_id, _, response in closed:
            await self._close_question(session_id, message_id, response)
        questions = [q for _, asked, _ in closed for q in asked]
        if not questions:
            return agent_message
        return self._controller.closed_questions_text(questions, agent_message)

    async def _close_question(
        self, session_id: str, message_id: str, response: dict
    ) -> None:
        """Record a set's response in the live buffer and on every connected
        client (the answering client already showed it optimistically)."""
        if self._chat and message_id:
            for m in self._chat._messages:
                if m.message_id == message_id:
                    m.question_response = response
                    break
        await self._broadcast(
            {
                "type": "question_answered",
                "data": {
                    "sessionId": session_id,
                    "messageId": message_id,
                    "response": response,
                },
            }
        )

    @staticmethod
    def stored_message(stored: Any) -> Dict[str, Any]:
        """A stored chat message in its wire shape."""
        return BrowserChatComponent._stored_to_chat_message(stored).to_dict()

    @staticmethod
    def stored_item(stored: Any) -> Dict[str, Any]:
        """A stored activity item in its wire shape."""
        return BrowserActionPanelComponent._item_payload(
            BrowserActionPanelComponent._stored_to_item(stored)
        )

    # ─────────────────────────────────────────────────────────────────────
    # Session Handlers (sidebar surface)
    # ─────────────────────────────────────────────────────────────────────

    def _session_info(self, session) -> Dict[str, Any]:
        """SessionInfo wire shape for a Session."""
        from agent_core.core.impl.llm import LLMCallType

        agent = self._controller.agent
        usage = agent.llm.last_request(session.id, LLMCallType.ACTION_SELECTION)
        streams = agent.event_stream_manager
        fold = (
            streams.get_stream_by_id(session.id).last_fold
            if streams.has_stream(session.id)
            else None
        )
        return {
            "id": session.id,
            "type": session.type,
            "title": session.title,
            "createdAt": session.created_at,
            "lastActiveAt": session.last_active_at,
            "agentAppProjectId": session.agent_app_project_id,
            "agentAppFrameworkKey": getattr(session, "agent_app_framework_key", None),
            "agentAppFrameworkPending": getattr(
                session, "agent_app_framework_pending", False
            ),
            "agentAppBuild": self._framework_host.build_info(session)
            if getattr(self, "_framework_host", None)
            else None,
            # Whether it is its app's main session, the app that opens beside
            # it, and every app it has shown.
            "agentAppMain": bool(session.agent_app_framework_key)
            and self._controller.agent.session_manager.app_main_session(
                session.agent_app_framework_key
            )
            is session,
            "shownAppKey": session.shown_app_key,
            "linkedAppKeys": session.linked_app_keys,
            "forkedFrom": (
                {"sessionId": session.forked_from, "at": session.forked_at}
                if session.forked_from
                else None
            ),
            "reasoningEffort": session.reasoning_effort,
            # The user's folder the chat works in, and the app it was started
            # from; null for a chat without one.
            "projectFolder": session.project_folder,
            "openedIn": session.opened_in,
            # The last decision request, for the context menu's context and
            # cache readout; null until the session's first request.
            "lastRequest": (
                {
                    "inputTokens": usage.input_tokens,
                    "cachedTokens": usage.cached_tokens,
                    "startedAt": round(usage.started_at * 1000),
                    "surface": usage.surface,
                    "model": usage.model,
                }
                if usage is not None
                else None
            ),
            # The stream's latest fold: until a request after it reports its
            # size, the readout takes it off the last request's.
            "lastFold": (
                {"at": round(fold.at * 1000), "freedTokens": fold.freed_tokens}
                if fold is not None
                else None
            ),
            # A fold the user asked for (/fold) is summarizing the stream.
            "folding": session.id in agent.folding_sessions,
        }

    @staticmethod
    def _is_draft(session_id: str) -> bool:
        """A conversation nobody has written in yet, which has no session:
        "new", or "new:<app>" for the one in an Agent App's panel."""
        return session_id == "new" or session_id.startswith("new:")

    async def _create_drafted_session(self, data: Dict[str, Any]):
        """The session a draft becomes with its first message: a chat, or a
        session in the Agent App whose panel it was written in."""
        app = data.get("agentApp")
        folder = data.get("projectFolder")
        return self._controller.agent.create_chat_session(
            project=(
                await asyncio.to_thread(checked_project, folder) if folder else None
            ),
            reasoning_effort=self._draft_reasoning(data),
            agent_app_framework_key=(
                self._framework_host.app_key(app.get("path"), app.get("appId"))
                if isinstance(app, dict)
                else None
            ),
        )

    @staticmethod
    def _draft_reasoning(data: Dict[str, Any]) -> Optional[ReasoningChoice]:
        """A draft chat's picker value from a message; None when untouched
        (the model's default level then applies)."""
        value = data.get("reasoningEffort")
        return ReasoningChoice(value) if value is not None else None

    async def _handle_session_delete(self, data: Dict[str, Any]) -> None:
        """Delete a session and its chat history. The main session is permanent."""
        from agent_core.core.session import MAIN_SESSION_ID

        session_id = (data.get("sessionId") or "").strip()
        if not session_id or session_id == MAIN_SESSION_ID:
            logger.warning(f"[SESSION] Refusing to delete session {session_id!r}")
            return
        try:
            # Durable rows (session, event stream, chat, activity) are purged
            # by the session-delete hook; here we drop the in-memory feeds
            # and notify clients.
            if not await self._controller.agent.delete_session(session_id):
                logger.warning(f"[SESSION] Delete refused for {session_id}")
                return
            self._chat.drop_session_messages(session_id)
            self._action_panel.drop_session_items(session_id)
            await self._broadcast(
                {
                    "type": "session_deleted",
                    "data": {"sessionId": session_id},
                }
            )
        except Exception as e:
            logger.error(f"[SESSION] Delete failed for {session_id}: {e}")

    async def _handle_session_fork(self, data: Dict[str, Any]) -> None:
        """Fork a session before one of its user messages (the message's fork
        action). The client that asked opens the copy, with that message in
        its input."""
        session_id = (data.get("sessionId") or "").strip()
        client_id = data.get("clientId")
        try:
            forked = await self.fork_session(
                session_id, data.get("messageId"), client_id
            )
        except Exception as e:
            logger.error(f"[SESSION] Fork failed for {session_id}: {e}", exc_info=True)
            forked = None
        if not forked:
            await self._broadcast(
                {"type": "session_fork_failed", "data": {"clientId": client_id}}
            )

    async def fork_session(
        self,
        session_id: str,
        message_id: Optional[str] = None,
        client_id: Optional[str] = None,
    ) -> bool:
        """Fork a session and show the copy: in the client that asked
        (``client_id``), or, for the /fork command, wherever the original is
        open. False when there is nothing to fork."""
        session = await self._controller.agent.fork_session(session_id, message_id)
        if session is None:
            return False
        # Before anything else runs: the event pump reads the new stream too.
        self._controller.skip_events(session.id)
        await self._broadcast(
            {
                "type": "session_forked",
                "data": {
                    "session": self._session_info(session),
                    "sourceId": session_id,
                    "clientId": client_id,
                    "messages": [
                        m.to_dict() for m in await self._chat.load_session(session.id)
                    ],
                    "actions": [
                        _row_for_windows(
                            BrowserActionPanelComponent._item_payload(item)
                        )
                        for item in await self._action_panel.load_session(session.id)
                    ],
                },
            }
        )
        return True

    async def _handle_session_rename(self, data: Dict[str, Any]) -> None:
        """Rename a session's sidebar title."""
        session_id = (data.get("sessionId") or "").strip()
        title = (data.get("title") or "").strip()
        if not session_id or not title:
            return
        try:
            self._controller.agent.rename_session(session_id, title)
            await self.broadcast_session_updated(session_id)
        except Exception as e:
            logger.error(f"[SESSION] Rename failed for {session_id}: {e}")

    async def _handle_session_reasoning_set(self, data: Dict[str, Any]) -> None:
        """Set a session's reasoning choice (the chat input's picker)."""
        session_id = (data.get("sessionId") or "").strip()
        if not session_id:
            return
        await self.set_session_reasoning(session_id, data.get("reasoningEffort"))

    async def set_session_reasoning(self, session_id: str, value: Any) -> None:
        try:
            choice = ReasoningChoice(value)
        except ValueError:
            logger.warning(
                f"[SESSION] Unknown reasoning choice {value!r} for {session_id}"
            )
            return
        if self._controller.agent.set_session_reasoning_effort(session_id, choice):
            await self.broadcast_session_updated(session_id)

    async def _handle_session_app_set(self, data: Dict[str, Any]) -> None:
        """Set the Agent App that opens beside a session (none: ``app`` null)."""
        session_id = (data.get("sessionId") or "").strip()
        app = data.get("app")
        key = (
            self._framework_host.app_key(app.get("path"), app.get("appId"))
            if isinstance(app, dict)
            else None
        )
        if session_id and self._controller.agent.session_manager.show_app(
            session_id, key
        ):
            await self.broadcast_session_updated(session_id)

    async def _handle_folder_browse(self, data: Dict[str, Any], ws) -> None:
        """List the folders of a folder on this computer, for the dialog that
        picks a chat's project folder."""
        try:
            reply = await asyncio.to_thread(browse, data.get("path"))
        except ProjectFolderError as e:
            reply = {"error": str(e)}
        self.send_only_to(ws, {"type": "folder_browse", "data": reply})

    async def _handle_session_previews(self, data: Dict[str, Any], ws) -> None:
        """Send the newest message of each session asked for: what an Agent
        App's panel lists its sessions with."""
        wanted = data.get("sessionIds")
        ids = (
            [x for x in wanted if isinstance(x, str)]
            if isinstance(wanted, list)
            else []
        )
        from app.usage import get_chat_storage

        previews = await asyncio.to_thread(get_chat_storage().get_latest_messages, ids)
        await self._send_to(
            ws, {"type": "session_previews", "data": {"previews": previews}}
        )

    async def _handle_reasoning_options_get(self, ws) -> None:
        """Send what the reasoning picker offers for the model in use.

        Read from the live LLM interface, so it reflects the model actually
        called (after any subscription substitution), not only the settings.
        """
        llm = self._controller.agent.llm
        options = llm.reasoning_options()
        lifetime = llm.prompt_cache_lifetime()
        data: Dict[str, Any] = {
            "success": True,
            "model": llm.model,
            "surface": llm.surface(),
            "configurable": options is not None,
            # The input budget (where the event stream is summarized) at each
            # choice: a reasoning level's output cap comes out of the window.
            "inputBudgets": {
                choice.value: llm.input_budget_for(choice) for choice in ReasoningChoice
            },
            "cacheLifetime": (
                {"kind": lifetime.kind.value, "seconds": lifetime.seconds}
                if lifetime is not None
                else None
            ),
            "reportsCachedTokens": llm.reports_cached_tokens(),
        }
        if options is not None:
            data.update(
                {
                    "choices": [choice.value for choice in options.choices],
                    "defaultLevel": options.default_level,
                    "providerDefault": options.provider_default,
                    "resolution": {
                        requested.value: effective.value
                        for requested, effective in options.resolution.items()
                    },
                }
            )
        await self._send_to(ws, {"type": "reasoning_options_get", "data": data})

    async def _handle_session_clear(self, data: Dict[str, Any]) -> None:
        """Clear a session's conversation (chat + activity rows and
        agent-side state)."""
        session_id = (data.get("sessionId") or "").strip() or "main"
        try:
            from app.usage import get_action_storage, get_chat_storage

            # Agent side first: it stops a run in flight, whose last rows
            # must go with the conversation rather than land after the clear.
            if not await self._controller.agent.clear_session(session_id):
                return
            await self._controller.event_bus.drain(session_id)
            try:
                # Ordered storage worker: runs after any insert still queued
                # for this session, so no message resurfaces after the clear.
                await self._chat.run_storage(
                    get_chat_storage().clear_messages, session_id
                )
            except Exception:
                pass
            try:
                get_action_storage().clear_items_later(session_id)
            except Exception:
                pass
            await self.broadcast_session_cleared(session_id)
        except Exception as e:
            logger.error(f"[SESSION] Clear failed for {session_id}: {e}")

    async def _handle_generative_ui_close(self, data: Dict[str, Any]) -> None:
        """The user closed a Generative UI output: its code goes from the
        chat storage and the session's events (a closed marker stays, so a
        later revision still numbers on), and every client drops it."""
        session_id = data.get("sessionId")
        artifact_id = data.get("artifactId")
        if not (
            isinstance(session_id, str)
            and session_id
            and isinstance(artifact_id, str)
            and artifact_id
        ):
            return
        try:
            await self._chat.close_ui_artifact(session_id, artifact_id)
            await asyncio.to_thread(
                self._controller.agent.close_ui_artifact, session_id, artifact_id
            )
        except Exception as e:
            logger.error(f"[GENERATIVE_UI] Close of {artifact_id} failed: {e}")
            return
        await self._broadcast(
            {
                "type": "generative_ui_closed",
                "data": {"sessionId": session_id, "artifactId": artifact_id},
            }
        )

    async def _handle_session_seen(self, data: Dict[str, Any]) -> None:
        """Acknowledge read status only after its SQLite transaction commits."""
        session_id = data.get("sessionId")
        message_id = data.get("messageId")
        if not isinstance(session_id, str) or not isinstance(message_id, str):
            return
        storage = self._chat._storage
        if storage is None:
            return
        seen = await self._chat.run_storage(
            storage.mark_session_seen, session_id, message_id
        )
        if seen is not None:
            await self._broadcast(
                {
                    "type": "session_seen",
                    "data": {"sessionId": session_id, "messageId": seen},
                }
            )

    async def _handle_session_list(self, ws=None) -> None:
        """Send the current session list."""
        message = {
            "type": "session_list",
            "data": {
                "sessions": [
                    self._session_info(s)
                    for s in self._controller.agent.session_manager.list_sessions()
                ]
            },
        }
        if ws is not None:
            await self._send_to(ws, message)
        else:
            await self._broadcast(message)

    async def broadcast_agent_stream(self, data: Dict[str, Any]) -> None:
        """Broadcast a decision reply as the model writes it (ReplyStream):
        its reasoning, the actions being prepared and the reply message so
        far ("update"), then which of them run ("end"). Not stored: the
        events the turn logs replace it."""
        await self._broadcast({"type": "agent_stream", "data": data})

    async def broadcast_session_created(
        self, session, client_id: Optional[str] = None
    ) -> None:
        """Show a new chat in every window's list."""
        await self._broadcast(
            {
                "type": "session_created",
                "data": {
                    "session": self._session_info(session),
                    "clientId": client_id,
                },
            }
        )

    async def broadcast_session_updated(self, session_id: str) -> None:
        """Broadcast a session's refreshed metadata (title, last-active, ...).

        Called by ui_controller.notify_session_updated and the rename handler.
        A memory session is not in the sidebar, so it is never sent.
        """
        session = self._controller.agent.session_manager.get(session_id)
        if session is None or session.type == SessionType.MEMORY:
            return
        await self._broadcast(
            {
                "type": "session_updated",
                "data": {"session": self._session_info(session)},
            }
        )

    async def broadcast_session_cleared(self, session_id: str) -> None:
        """Drop a session's rendered conversation on every client.

        Called by the /clear command (which has already cleared storage and
        agent-side state) and by the session_clear handler. The activity
        feed is part of the conversation, so its items go with it. The
        session started over, so its info (a chat's title, the reasoning
        menu's context readout) is sent again too.
        """
        self._chat.drop_session_messages(session_id)
        self._action_panel.drop_session_items(session_id)
        await self._broadcast(
            {
                "type": "session_cleared",
                "data": {"sessionId": session_id},
            }
        )
        await self.broadcast_session_updated(session_id)

    # ─────────────────────────────────────────────────────────────────────
    # Settings Operation Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_settings_get(self) -> None:
        """Get current settings."""
        try:
            result = get_general_settings()
            settings = {
                "agentName": result.get("agent_name", "CraftBot"),
                "language": result.get("language", "en"),
                "mascotColors": result.get("mascot_colors"),
                "keepAwake": result.get("keep_awake"),
            }

            await self._broadcast(
                {
                    "type": "settings_get",
                    "data": {
                        "settings": settings,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "settings_get",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    # ── Import from another agent (Settings > General) ──

    @functools.cached_property
    def _agent_import(self) -> "AgentImport":
        from app.agent_import import AgentImport
        from app.ui_layer.settings.memory_settings import is_memory_enabled

        agent = self._controller.agent
        return AgentImport(
            files=AGENT_FILE_SYSTEM_PATH,
            record=APP_DATA_PATH / "agent_imports.json",
            remember=agent.event_stream_manager.queue_for_memory,
            proactive_manager=agent.proactive_manager,
            memory_enabled=is_memory_enabled,
        )

    async def _handle_agent_import_message(
        self, msg_type: str, data: Dict[str, Any], ws: Any
    ) -> None:
        """Find agents of other apps, show what one would bring, bring it."""
        from app.agent_import import ImportRefused
        from app.agent_import.service import Choice

        service, path = self._agent_import, str(data.get("path") or "")
        reply: Dict[str, Any] = {"success": True}
        try:
            source = str(data.get("source") or "")
            if msg_type == "agent_import_find":
                reply["sources"] = await asyncio.to_thread(service.find)
            elif msg_type == "agent_import_look":
                reply["agents"] = await asyncio.to_thread(service.look, source)
            elif msg_type == "agent_import_open":
                reply["agents"] = await asyncio.to_thread(
                    service.take_path, source, path
                )
            elif msg_type == "agent_import_discard":
                await asyncio.to_thread(service.close)
                return
            elif msg_type == "agent_import_plan":
                reply["plan"] = await asyncio.to_thread(service.plan, path)
            elif msg_type == "agent_import_apply":
                choice = Choice.from_dict(data.get("choice"))
                reply["result"] = await asyncio.to_thread(service.apply, path, choice)
                await self._after_agent_import(reply["result"])
            else:
                return
        except ImportRefused as e:
            reply = {"success": False, "error": str(e)}
        except Exception as e:
            logger.error(f"[AGENT IMPORT] {msg_type} failed: {e}", exc_info=True)
            reply = {"success": False}
        await self._send_to(ws, {"type": msg_type, "data": reply})

    async def _agent_import_upload(self, request: "web.Request") -> "web.Response":
        """A folder or a file dropped into the import window. ``list`` says
        which files of a folder to send, ``folder`` and ``file`` take them."""
        from aiohttp import web

        from app.agent_import import ImportRefused
        from app.agent_import.uploads import TooLarge

        service, kind = self._agent_import, request.match_info["kind"]
        try:
            if kind == "list":
                paths = (await request.json()).get("paths")
                paths = [p for p in paths or [] if isinstance(p, str)]
                wanted = await asyncio.to_thread(service.uploads.wanted, paths)
                return web.json_response({"success": True, "wanted": wanted})
            agents = await self._take_agent_import(request, kind)
            return web.json_response({"success": True, "agents": agents})
        except TooLarge:
            reply = {"success": False, "error": tui("agent_import_too_large")}
        except ImportRefused as e:
            reply = {"success": False, "error": str(e)}
        except Exception as e:
            logger.error(f"[AGENT IMPORT] Upload failed: {e}", exc_info=True)
            reply = {"success": False}
        return web.json_response(reply)

    async def _take_agent_import(self, request: Any, kind: str) -> List[Dict[str, Any]]:
        service, fields, folder, file = self._agent_import, {}, None, None
        async for part in await request.multipart():
            name = part.name or ""
            if not name.startswith("file:"):
                fields[name] = await part.text()
                continue
            if folder is None:
                folder = await asyncio.to_thread(
                    service.uploads.folder, fields.get("name", "")
                )
            path = name[len("file:") :]
            if kind == "file":
                file = target = folder.with_name("dropped-file")
            else:
                target = service.uploads.place(folder, path)
            with open(target, "wb") as out:
                while chunk := await part.read_chunk(256 * 1024):
                    out.write(chunk)
        source = fields.get("source", "")
        if kind == "folder":
            return await asyncio.to_thread(service.take_path, source, str(folder))
        return await asyncio.to_thread(self._take_dropped_file, source, file, fields)

    def _take_dropped_file(
        self, source: str, file: Any, fields: Dict[str, str]
    ) -> List[Dict[str, Any]]:
        import tempfile

        # Taking it makes a new folder where it lies.
        with tempfile.TemporaryDirectory(prefix="craftbot-import-") as temporary:
            moved = Path(shutil.move(str(file), str(Path(temporary) / "dropped")))
            return self._agent_import.take_file(source, moved, fields.get("name", ""))

    async def _after_agent_import(self, result: Dict[str, Any]) -> None:
        """Let the agent and every window use what an import brought."""
        agent = self._controller.agent
        if result.get("persona") or result.get("about"):
            await asyncio.to_thread(agent.memory_manager.update)
            notify_resource_changed(Resource.AGENT_FILES)
        if result.get("name"):
            await self._handle_settings_update({"agentName": result["name"]})
        if result.get("skills", {}).get("added"):
            reload_skills()
            notify_resource_changed(Resource.SKILLS)
        if result.get("schedules", {}).get("added"):
            notify_resource_changed(Resource.PROACTIVE)
        if result.get("tools", {}).get("added"):
            notify_resource_changed(Resource.MCP_SERVERS)
        if result.get("memory"):
            try:
                await agent.start_memory_run("manual")
            except Exception as e:
                # The notes wait in the queue for the next run.
                logger.warning(f"[AGENT IMPORT] Memory run not started: {e}")

    async def _offer_agent_import(self) -> None:
        """Say once, in the main chat, that agents of other apps are here."""
        from app.onboarding import onboarding_manager

        if (
            onboarding_manager.needs_hard_onboarding
            or onboarding_manager.needs_soft_onboarding
        ):
            return
        try:
            found = await asyncio.to_thread(self._agent_import.first_offer)
        except OSError as e:
            logger.warning(f"[AGENT IMPORT] Could not look for agents: {e}")
            return
        if found:
            names = [
                a.name if a.name == a.app else f"{a.name} ({a.app})" for a in found[:5]
            ]
            await self._display_chat_message(
                "System", tui("agent_import_found", agents=", ".join(names)), "system"
            )

    async def _handle_settings_update(self, settings: Dict[str, Any]) -> None:
        """Update settings."""
        try:
            # Convert frontend camelCase to snake_case
            update_data = {}
            if "agentName" in settings:
                update_data["agent_name"] = settings["agentName"]
            if "language" in settings:
                update_data["language"] = settings["language"]
            if "mascotColors" in settings:
                update_data["mascot_colors"] = settings["mascotColors"]
            desktop = settings.get("desktopMascot")
            if isinstance(desktop, dict):
                update_data["desktop_mascot"] = {
                    _DESKTOP_MASCOT_KEYS.get(key, key): value
                    for key, value in desktop.items()
                }
            if "keepAwake" in settings:
                update_data["keep_awake"] = settings["keepAwake"]

            result = update_general_settings(update_data)

            if result.get("success"):
                if "desktop_mascot" in update_data:
                    self._desktop_mascot.apply()
                await self._broadcast(
                    {
                        "type": "settings_update",
                        "data": {
                            "settings": settings,
                            "success": True,
                        },
                    }
                )
            else:
                await self._broadcast(
                    {
                        "type": "settings_update",
                        "data": {
                            "success": False,
                            "error": result.get("error", "Unknown error"),
                        },
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "settings_update",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_agent_file_read(self, filename: str) -> None:
        """Read an agent file system file (USER.md or AGENT.md)."""
        result = read_agent_file(filename)

        if result.get("success"):
            await self._broadcast(
                {
                    "type": "agent_file_read",
                    "data": {
                        "filename": filename,
                        "content": result.get("content"),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "agent_file_read",
                    "data": {
                        "filename": filename,
                        "content": None,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_agent_file_write(self, filename: str, content: str) -> None:
        """Write to an agent file system file (USER.md or AGENT.md)."""
        result = write_agent_file(filename, content)

        if result.get("success"):
            # Update memory index after file change
            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "agent_file_write",
                    "data": {
                        "filename": filename,
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "agent_file_write",
                    "data": {
                        "filename": filename,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_agent_file_restore(self, filename: str) -> None:
        """Restore an agent file from template."""
        result = restore_agent_file(filename)

        if result.get("success"):
            # Update memory index after file change
            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "agent_file_restore",
                    "data": {
                        "filename": filename,
                        "content": result.get("content"),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "agent_file_restore",
                    "data": {
                        "filename": filename,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_reset(self, data: dict | None = None) -> None:
        """Reset agent state.

        If ``data`` carries a ``components`` list (from the settings checklist),
        only those parts are reset. With no components it's a full reset
        (equivalent to /reset).
        """
        components = None
        if isinstance(data, dict):
            raw = data.get("components")
            if isinstance(raw, list):
                components = [str(c) for c in raw]

        # Snapshot session ids before the reset: sessions deleted inside
        # reset_agent_state bypass _handle_session_delete, so no
        # session_deleted broadcasts happen — we diff and emit them below.
        sessions_before = {
            s.id
            for s in self._controller.agent.session_manager.list_sessions(
                include_archived=True
            )
        }

        result = await reset_agent_state(self._controller, components=components)

        if result.get("success") and (components is None or "memory" in components):
            await asyncio.to_thread(self._agent_import.forget_memory)

        if result.get("success"):
            # Chats (id "sessions", plus the "conversation" alias):
            # clear transcripts, the action panel, and push the session list
            # so extra chats drop from the sidebar without a refresh.
            chats_reset = (
                components is None
                or "sessions" in components
                or "conversation" in components
            )
            if chats_reset:
                await self._chat.clear()
                await self._action_panel.clear()
                await self._handle_session_list()

            # Tell clients which sessions the reset deleted so the sidebar
            # (and each session's messages/activity/draft state) updates
            # without a page refresh — the frontend session list is
            # server-owned and only reacts to session_* events.
            sessions_after = {
                s.id
                for s in self._controller.agent.session_manager.list_sessions(
                    include_archived=True
                )
            }
            for sid in sessions_before - sessions_after:
                await self._broadcast(
                    {
                        "type": "session_deleted",
                        "data": {"sessionId": sid},
                    }
                )

            # Publish the registry after reset so all app views reconcile.
            if components is not None and "agentapp" in components:
                await self._handle_agent_app_list()

            await self._broadcast(
                {
                    "type": "reset",
                    "data": {
                        "success": True,
                        "message": result.get("message", "Agent state has been reset."),
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "reset",
                    "data": {
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # Skill creation from a session
    # ─────────────────────────────────────────────────────────────────────

    # Workflow ids of CraftBot's internal skill/memory infrastructure runs.
    # Exposed to the frontend via skill_meta so it can hide "Create Skill"
    # affordances on internal workflow activity.
    _INTERNAL_WORKFLOW_IDS = frozenset(
        {
            "skill_creation",
            "skill_improvement",
            "memory_processing",
        }
    )

    # The union of every skill in the repo with `user-invocable: false`.
    # A run whose loaded skills intersect this set is system-spawned;
    # exposed to the frontend via skill_meta.
    _INTERNAL_SKILL_NAMES = frozenset(
        {
            "craftbot-skill-creator",
            "craftbot-skill-improve",
            "memory-processor",
            "heartbeat-processor",
            "cron-job-runner",
            "user-profile-interview",
            "day-planner",
            "week-planner",
            "month-planner",
        }
    )

    # Names the user may not type into the SkillCreatorModal (validated in
    # _handle_create_skill_from_session). Kept separate from
    # _INTERNAL_SKILL_NAMES because the two answer different questions:
    #   _INTERNAL_SKILL_NAMES → "is this run a system workflow?" (hides the
    #     Create Skill affordance)
    #   _RESERVED_SKILL_NAMES → "is this *name* one the user can claim?"
    #     (modal input validation)
    # The contents happen to coincide today, but a future user-invocable
    # skill that we still don't want overwritten would belong only here,
    # and an internal skill we'd let users replace would belong only in
    # _INTERNAL_SKILL_NAMES — keeping them split avoids a re-split later.
    _RESERVED_SKILL_NAMES = frozenset(
        {
            "craftbot-skill-creator",
            "craftbot-skill-improve",
            "memory-processor",
            "user-profile-interview",
            "heartbeat-processor",
            "cron-job-runner",
            "day-planner",
            "week-planner",
            "month-planner",
        }
    )

    _SKILL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,63}$")

    def _get_skill_meta(self) -> Dict[str, Any]:
        return {
            "internalWorkflowIds": sorted(self._INTERNAL_WORKFLOW_IDS),
            "internalSkillNames": sorted(self._INTERNAL_SKILL_NAMES),
            "reservedSkillNames": sorted(self._RESERVED_SKILL_NAMES),
        }

    async def _handle_create_skill_from_session(self, data: Dict[str, Any]) -> None:
        """
        Queue a skill-creation/improvement workflow run in the main session,
        using a chat session's transcript as evidence. Writes a per-session
        SKILL_SOURCE markdown file before emitting the trigger.
        """
        response_type = "create_skill_from_session"

        async def _err(msg: str) -> None:
            await self._broadcast(
                {
                    "type": response_type,
                    "data": {"success": False, "error": msg},
                }
            )

        # ---- Validate request shape ----------------------------------
        source_session_id = (data.get("sessionId") or "").strip()
        mode = data.get("mode")
        skill_name_raw = (data.get("skillName") or "").strip()
        target_skill_raw = (data.get("targetSkill") or "").strip()

        if mode == "create":
            workflow_id = "skill_creation"
            workflow_skill = "craftbot-skill-creator"
            target = skill_name_raw
            verb = "Create"
        elif mode == "improve":
            workflow_id = "skill_improvement"
            workflow_skill = "craftbot-skill-improve"
            target = target_skill_raw or skill_name_raw
            verb = "Improve"
        else:
            await _err("invalid_mode")
            return

        if not source_session_id:
            await _err("missing_session_id")
            return
        if not target:
            await _err("missing_skill_name")
            return
        if not self._SKILL_NAME_PATTERN.fullmatch(target):
            await _err("invalid_skill_name")
            return
        if target in self._RESERVED_SKILL_NAMES:
            await _err("reserved_skill_name")
            return

        # ---- Look up source transcript -------------------------------
        # The session's event stream is the durable record of what
        # happened. Prefer the live stream; fall back to the persisted
        # copy in session storage.
        agent = self._controller.agent
        session = agent.session_manager.get(source_session_id)

        head_summary: Optional[str] = None
        records: List[Any] = []
        if agent.event_stream_manager.has_stream(source_session_id):
            stream = agent.event_stream_manager.get_stream_by_id(source_session_id)
            head_summary = stream.head_summary
            records = list(stream.tail_events)
        else:
            try:
                from app.usage.session_storage import get_session_storage

                head_summary, records = get_session_storage().get_event_stream(
                    source_session_id
                )
            except Exception:
                head_summary, records = None, []

        if session is None and not records and not head_summary:
            await _err("source_session_not_found")
            return

        # ---- Skill existence checks ----------------------------------
        skills_dir = Path(__file__).resolve().parents[3] / "skills"
        target_dir = skills_dir / target
        target_skill_md = target_dir / "SKILL.md"

        if mode == "create":
            if target_skill_md.exists():
                await _err("skill_already_exists")
                return
            try:
                from app.ui_layer.settings.skill_settings import get_skill_info

                if get_skill_info(target):
                    await _err("skill_already_exists")
                    return
            except Exception:
                pass
        else:  # improve
            if not target_skill_md.exists():
                await _err("skill_not_found")
                return

        source_md_path: Optional[Path] = None
        try:
            # ---- Build SKILL_SOURCE_<session_id>.md ------------------
            from app.config import AGENT_FILE_SYSTEM_PATH

            source_md_path = (
                Path(AGENT_FILE_SYSTEM_PATH) / f"SKILL_SOURCE_{source_session_id}.md"
            )
            source_md_path.parent.mkdir(parents=True, exist_ok=True)
            existing_skill_md = target_skill_md if mode == "improve" else None
            source_md_path.write_text(
                self._build_skill_source_md(
                    mode=mode,
                    target_skill=target,
                    session_id=source_session_id,
                    session_title=session.title if session else "",
                    head_summary=head_summary,
                    records=records,
                    existing_skill_md=existing_skill_md,
                ),
                encoding="utf-8",
            )

            # ---- Queue the workflow run ------------------------------
            # Use absolute paths in the instruction so the agent can pass
            # them verbatim to read_file / stream_edit. With relative
            # paths the agent has been observed mistakenly prepending the
            # source-file's prefix (`agent_file_system/`), landing the new
            # SKILL.md inside the agent file system instead of `skills/`.
            absolute_source_path = source_md_path.resolve()
            absolute_target_path = target_skill_md.resolve()
            instruction = (
                f"SILENT BACKGROUND TASK — do not message the user.\n"
                f"{verb} skill '{target}'.\n"
                f"Source file (read this — absolute path, use verbatim): {absolute_source_path}\n"
                f"Target file (write the new SKILL.md here — absolute path, use verbatim): {absolute_target_path}\n"
                f"Mode: {mode}\n"
                f"Skill name: {target}\n"
                f"Read the source file, follow the {workflow_skill} skill instructions, "
                f"and write the new skill to the target file (use the absolute target "
                f"path verbatim)."
            )

            from agent_core.core.session import MAIN_SESSION_ID
            from app.triggers import TriggerSource, TriggerSpec

            await agent.trigger_service.emit(
                TriggerSpec(
                    source=TriggerSource.SKILL_WORKFLOW,
                    description=instruction,
                    priority=60,
                    session_id=MAIN_SESSION_ID,
                    payload={
                        "workflow_skills": [workflow_skill],
                        "workflow_action_sets": ["file_operations"],
                        "skill_workflow": {
                            "workflow": workflow_id,
                            "skill_name": target,
                        },
                    },
                )
            )

            # Acknowledge in the chat immediately so the user sees the
            # work being picked up. The agent follows up when the workflow
            # completes (see craftbot-skill-* SKILL.md).
            ack_text = (
                f"Creating skill `{target}` from this session."
                if mode == "create"
                else f"Improving skill `{target}` based on this session."
            )
            try:
                await self._display_chat_message("System", ack_text, "system")
            except Exception as e:
                logger.debug(f"[SKILL_CREATOR] ack chat message failed: {e}")

            await self._broadcast(
                {
                    "type": response_type,
                    "data": {
                        "success": True,
                        "sessionId": source_session_id,
                        "skillName": target,
                        "mode": mode,
                    },
                }
            )
            return

        except Exception as e:
            logger.warning(f"[SKILL_CREATOR] handler failed: {e}", exc_info=True)
            # Best-effort cleanup of the source file we wrote.
            if source_md_path is not None:
                try:
                    source_md_path.unlink()
                except Exception:
                    pass
            await _err(str(e) or "internal_error")
            return

    def _build_skill_source_md(
        self,
        *,
        mode: str,
        target_skill: str,
        session_id: str,
        session_title: str,
        head_summary: Optional[str],
        records: List[Any],
        existing_skill_md: Optional[Path],
    ) -> str:
        """Compose the per-session SKILL_SOURCE markdown file from the
        session's event stream (live or persisted).

        Sections:
          frontmatter (mode, target_skill, source_session_id, generated_at)
          ## Session             — sidebar title
          ## Earlier history     — head_summary, when the stream was rolled up
          ## Event transcript    — every tail event (kind, timestamp, message)
          ## Existing SKILL.md   — verbatim, improve mode only
        """
        FIELD_CAP = 2048
        SUMMARY_CAP = 8192

        def truncate(value: Optional[str], cap: int = FIELD_CAP) -> str:
            if value is None:
                return "(none)"
            text = str(value)
            if len(text) <= cap:
                return text
            return text[:cap] + f"\n…[truncated {len(text) - cap} chars]"

        lines: List[str] = [
            "---",
            f"mode: {mode}",
            f"target_skill: {target_skill}",
            f"source_session_id: {session_id}",
            f"generated_at: {datetime.utcnow().isoformat()}Z",
            "---",
            "",
            "# Source Session Context",
            "",
            "## Session",
            session_title or "(untitled)",
            "",
        ]

        if head_summary:
            lines.extend(
                [
                    "## Earlier history (summarized)",
                    "",
                    truncate(head_summary, SUMMARY_CAP),
                    "",
                ]
            )

        lines.extend(["## Event transcript", ""])

        if not records:
            lines.append("(no recorded events)")
        else:
            for idx, record in enumerate(records, 1):
                ev = record.event
                lines.append(f"### [{idx}] {ev.kind} — {ev.iso_ts}")
                lines.append(truncate(ev.message))
                lines.append("")

        if existing_skill_md is not None:
            lines.append("## Existing SKILL.md")
            lines.append("")
            try:
                existing = existing_skill_md.read_text(encoding="utf-8")
            except Exception as e:
                existing = f"(failed to read: {e})"
            lines.append("```")
            lines.append(existing)
            lines.append("```")

        return "\n".join(lines)

    # ─────────────────────────────────────────────────────────────────────
    # Scheduler/Proactive Operation Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_scheduler_config_get(self) -> None:
        """Get scheduler configuration."""
        result = get_scheduler_config()

        if result.get("success"):
            # Get current status from scheduler if available
            agent = self._controller.agent
            scheduler_status = {}
            if hasattr(agent, "scheduler") and agent.scheduler:
                scheduler_status = agent.scheduler.get_status()

            await self._broadcast(
                {
                    "type": "scheduler_config_get",
                    "data": {
                        "config": result.get("config"),
                        "status": scheduler_status,
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "scheduler_config_get",
                    "data": {
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_scheduler_config_update(self, updates: Dict[str, Any]) -> None:
        """Update scheduler configuration."""
        try:
            # Convert frontend format to UI layer format
            config_updates = {}

            if "enabled" in updates:
                config_updates["enabled"] = updates["enabled"]

            if "schedules" in updates:
                # Convert schedule array to dict format for UI layer
                schedule_updates = {}
                for schedule_update in updates["schedules"]:
                    schedule_id = schedule_update.get("id")
                    if schedule_id:
                        schedule_updates[schedule_id] = {
                            k: v for k, v in schedule_update.items() if k != "id"
                        }
                config_updates["schedule_updates"] = schedule_updates

            result = update_scheduler_config(config_updates)

            if result.get("success"):
                # Update runtime scheduler if available
                agent = self._controller.agent
                if hasattr(agent, "scheduler") and agent.scheduler:
                    # Toggle individual schedules at runtime
                    # Note: Master proactive toggle is handled separately via proactive_mode_set
                    # which updates settings.json, not scheduler_config.json
                    if "schedules" in updates:
                        for schedule_update in updates["schedules"]:
                            schedule_id = schedule_update.get("id")
                            if schedule_id and "enabled" in schedule_update:
                                await toggle_schedule_runtime(
                                    agent.scheduler,
                                    schedule_id,
                                    schedule_update["enabled"],
                                )

                # Re-read config for response
                config_result = get_scheduler_config()

                await self._broadcast(
                    {
                        "type": "scheduler_config_update",
                        "data": {
                            "config": config_result.get("config", {}),
                            "success": True,
                        },
                    }
                )
            else:
                await self._broadcast(
                    {
                        "type": "scheduler_config_update",
                        "data": {
                            "success": False,
                            "error": result.get("error", "Unknown error"),
                        },
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "scheduler_config_update",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_cron_jobs_get(self, frequency: str = None) -> None:
        """Send the cron jobs in PROACTIVE.md."""
        agent = self._controller.agent
        proactive_manager = getattr(agent, "proactive_manager", None)

        # Reload from file before listing
        if proactive_manager:
            reload_proactive_manager(proactive_manager)

        result = get_cron_jobs(
            proactive_manager, frequency=frequency, enabled_only=False
        )

        if result.get("success"):
            # The chat each job runs in; None once that chat is deleted.
            sessions = getattr(agent, "session_manager", None)

            def _chat(session_id):
                return sessions.get(session_id) if sessions else None

            # Convert to frontend format (camelCase)
            jobs_data = [
                {
                    "id": job.get("id"),
                    "name": job.get("name"),
                    "frequency": job.get("frequency"),
                    "instruction": job.get("instruction"),
                    "enabled": job.get("enabled"),
                    "priority": job.get("priority"),
                    "permissionTier": job.get("permission_tier"),
                    "sessionId": job.get("session_id"),
                    "sessionTitle": getattr(
                        _chat(job.get("session_id")), "title", None
                    ),
                    "available": _chat(job.get("session_id")) is not None,
                    "time": job.get("time"),
                    "day": job.get("day"),
                    "runCount": job.get("run_count", 0),
                    "lastRun": job.get("last_executed"),
                    "nextRun": job.get("next_run"),
                    "outcomeHistory": job.get("outcome_history", []),
                }
                for job in result.get("jobs", [])
            ]
            data = {"jobs": jobs_data, "success": True}
        else:
            data = {
                "jobs": [],
                "success": False,
                "error": result.get("error", "Unknown error"),
            }
        await self._broadcast({"type": "cron_jobs_get", "data": data})

    async def _handle_cron_job_add(self, job_data: Dict[str, Any]) -> None:
        """Add a cron job."""
        agent = self._controller.agent
        proactive_manager = getattr(agent, "proactive_manager", None)

        result = add_cron_job(
            proactive_manager,
            name=job_data.get("name", "New cron job"),
            frequency=job_data.get("frequency", "daily"),
            instruction=job_data.get("instruction", ""),
            enabled=job_data.get("enabled", True),
            priority=job_data.get("priority", 50),
            permission_tier=job_data.get("permissionTier", 1),
            time=job_data.get("time"),
            day=job_data.get("day"),
        )

        if result.get("success"):
            data = {"jobId": result.get("job", {}).get("id"), "success": True}
        else:
            data = {"success": False, "error": result.get("error", "Unknown error")}
        await self._broadcast({"type": "cron_job_add", "data": data})

    async def _handle_cron_job_update(
        self, job_id: str, updates: Dict[str, Any]
    ) -> None:
        """Update a cron job."""
        agent = self._controller.agent
        proactive_manager = getattr(agent, "proactive_manager", None)

        # Convert camelCase to snake_case for the UI layer
        field_names = {
            "name": "name",
            "instruction": "instruction",
            "enabled": "enabled",
            "priority": "priority",
            "permissionTier": "permission_tier",
            "time": "time",
            "day": "day",
            "frequency": "frequency",
            "sessionId": "session_id",
        }
        update_dict = {
            field: updates[key] for key, field in field_names.items() if key in updates
        }

        result = update_cron_job(proactive_manager, job_id, update_dict)

        data = {"jobId": job_id, "success": bool(result.get("success"))}
        if not result.get("success"):
            data["error"] = result.get("error", "Unknown error")
        await self._broadcast({"type": "cron_job_update", "data": data})

    async def _handle_cron_job_remove(self, job_id: str) -> None:
        """Remove a cron job."""
        agent = self._controller.agent
        proactive_manager = getattr(agent, "proactive_manager", None)

        result = remove_cron_job(proactive_manager, job_id)

        if result.get("success"):
            data = {"jobId": job_id, "removed": True, "success": True}
        else:
            data = {
                "jobId": job_id,
                "success": False,
                "error": result.get("error", "Unknown error"),
            }
        await self._broadcast({"type": "cron_job_remove", "data": data})

    async def _handle_cron_jobs_reset(self) -> None:
        """Reset the cron jobs (restore PROACTIVE.md from the template)."""
        result = reset_cron_jobs()

        if result.get("success"):
            agent = self._controller.agent
            proactive_manager = getattr(agent, "proactive_manager", None)
            if proactive_manager:
                reload_proactive_manager(proactive_manager)
            data = {"success": True}
        else:
            data = {"success": False, "error": result.get("error", "Unknown error")}
        await self._broadcast({"type": "cron_jobs_reset", "data": data})

    async def _handle_heartbeat_checklist_get(self, ws=None) -> None:
        """Send the Heartbeat checklist (what the heartbeat reads each tick)."""
        proactive_manager = getattr(self._controller.agent, "proactive_manager", None)
        result = get_heartbeat_checklist(proactive_manager)
        if result.get("success"):
            data = {"success": True, "checklist": result["checklist"]}
        else:
            data = {"success": False, "error": result.get("error", "Unknown error")}
        await self._send_to(ws, {"type": "heartbeat_checklist_get", "data": data})

    async def _handle_heartbeat_checklist_set(self, checklist: str) -> None:
        """Replace the Heartbeat checklist."""
        proactive_manager = getattr(self._controller.agent, "proactive_manager", None)
        result = set_heartbeat_checklist(proactive_manager, str(checklist or ""))
        data = {"success": bool(result.get("success"))}
        if not result.get("success"):
            data["error"] = result.get("error", "Unknown error")
        await self._broadcast({"type": "heartbeat_checklist_set", "data": data})

    async def _handle_proactive_file_read(self) -> None:
        """Read the raw PROACTIVE.md file content."""
        result = read_agent_file("PROACTIVE.md")

        if result.get("success"):
            await self._broadcast(
                {
                    "type": "proactive_file_read",
                    "data": {
                        "content": result.get("content"),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "proactive_file_read",
                    "data": {
                        "content": None,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_security_message(
        self, msg_type: str, data: Dict[str, Any]
    ) -> None:
        """Settings > Security and the approval card."""
        from app.ui_layer.settings import security_settings as sec

        if msg_type == "security_get":
            reply_type, result = "security_state", sec.get_security_state()
        elif msg_type == "security_set_level":
            reply_type, result = (
                "security_state",
                sec.set_security_level(str(data.get("level", ""))),
            )
        elif msg_type == "security_update":
            reply_type, result = (
                "security_state",
                sec.update_security_settings(data.get("changes") or {}),
            )
        elif msg_type == "security_reset":
            reply_type, result = "security_state", sec.reset_security_settings()
        elif msg_type == "security_approval_response":
            reply_type, result = (
                "security_approval_answer",
                sec.answer_approval(data.get("id", ""), str(data.get("decision", ""))),
            )
        elif msg_type == "security_approvals_list":
            reply_type, result = "security_approvals_pending", sec.pending_approvals()
        elif msg_type == "security_check_run":
            reply_type, result = "security_check", sec.run_security_check()
        elif msg_type == "security_check_fix":
            reply_type, result = (
                "security_check",
                sec.fix_security_check(str(data.get("id", ""))),
            )
        else:
            return
        if reply_type == "security_state" and not result.get("success", False):
            # A refused change still carries the current settings, so no
            # window is left showing a toggle in a state that was not saved.
            result = {
                **sec.get_security_state(),
                "success": False,
                "error": result.get("error"),
            }
        await self._broadcast({"type": reply_type, "data": result})

    # ── Phone access (Settings > Phone) ──

    def _chat_title(self, session_id: str) -> str:
        """What a notification calls a chat."""
        from app.onboarding import onboarding_manager

        session = self._controller.agent.session_manager.get(session_id)
        if session is None or session_id == MAIN_SESSION_ID:
            return onboarding_manager.state.agent_name or "CraftBot"
        return session.title

    def _broadcast_phone_state(self) -> None:
        asyncio.get_running_loop().create_task(
            self._broadcast({"type": "phone_state", "data": self._phone.state()})
        )

    def _phone_ui(self):
        """Middleware: what a phone opens is the browser interface, also in
        the terminal edition."""
        from aiohttp import web

        serve = _make_static_or_spa(FRONTEND_DIST, self._port)

        @web.middleware
        async def phone_ui(request, handler):
            if (
                DEVICE_HEADER not in request.headers
                or request.path == "/ws"
                or request.path.startswith("/api/")
            ):
                return await handler(request)
            return await serve(request)

        return phone_ui

    async def _handle_phone_message(
        self, msg_type: str, data: Dict[str, Any], ws: Any
    ) -> None:
        """Settings > Phone. Letting phones in or out is for this computer; a
        phone can only disconnect itself."""
        caller = self._phone_clients.get(ws)
        reply: Dict[str, Any] = {"success": True}
        try:
            if msg_type == "phone_get":
                await self._send_to(
                    ws, {"type": "phone_state", "data": self._phone.state()}
                )
                return
            if caller and not (msg_type == "phone_remove" and data.get("id") == caller):
                raise PhoneError(tui("phone_computer_only"))
            if msg_type == "phone_set_enabled":
                if data.get("enabled") and not (FRONTEND_DIST / "index.html").is_file():
                    raise PhoneError(tui("phone_no_interface"))
                await self._phone.set_enabled(bool(data.get("enabled")))
            elif msg_type == "phone_set_address":
                await self._phone.set_address(str(data.get("address") or ""))
            elif msg_type == "phone_pair":
                reply.update(self._phone.new_code())
            elif msg_type == "phone_remove":
                self._phone.remove(str(data.get("id") or ""))
            else:
                return
        except PhoneError as e:
            reply = {"success": False, "error": str(e)}
        # A code goes to the window that asked for it, and to no other.
        await self._send_to(ws, {"type": msg_type, "data": reply})

    async def _handle_proactive_mode_get(self) -> None:
        """Get the current proactive mode status."""
        result = get_proactive_mode()

        await self._broadcast(
            {
                "type": "proactive_mode_get",
                "data": {
                    "enabled": result.get("enabled", True),
                    "success": result.get("success", False),
                    "error": result.get("error"),
                },
            }
        )

    async def _handle_proactive_mode_set(self, enabled: bool) -> None:
        """Set the proactive mode on or off."""
        result = set_proactive_mode(enabled)
        # Due cron jobs wake the scheduler only while proactive mode is on.
        scheduler = getattr(self._controller.agent, "scheduler", None)
        if result.get("success") and scheduler is not None:
            scheduler.rearm_proactive()

        await self._broadcast(
            {
                "type": "proactive_mode_set",
                "data": {
                    "enabled": result.get("enabled", enabled),
                    "success": result.get("success", False),
                    "error": result.get("error"),
                },
            }
        )

    async def _handle_proactive_schedule_get(self, ws=None) -> None:
        """Send the heartbeat interval + planner schedules to the panel."""
        result = get_proactive_schedule()
        if result.get("success"):
            data = {
                "success": True,
                "heartbeatMinutes": result["heartbeat_minutes"],
                "heartbeatOptions": result["heartbeat_options"],
                "dayPlannerTime": result["day_planner_time"],
                "weekPlannerDay": result["week_planner_day"],
                "weekPlannerTime": result["week_planner_time"],
                "monthPlannerDay": result["month_planner_day"],
                "monthPlannerTime": result["month_planner_time"],
            }
        else:
            data = {"success": False, "error": result.get("error", "Unknown error")}
        await self._send_to(ws, {"type": "proactive_schedule_get", "data": data})

    async def _handle_proactive_schedule_set(self, data: dict) -> None:
        """Apply the heartbeat interval and/or planner schedules.

        Like the memory-processing time: applied live via update_schedule
        (persists + reschedules), or through the config file when the
        scheduler holds no runtime copy (master switch off).
        """
        try:
            updates: Dict[str, str] = {}
            if "heartbeatMinutes" in data:
                updates[HEARTBEAT_SCHEDULE_ID] = heartbeat_schedule_expression(
                    int(data["heartbeatMinutes"])
                )
            if "dayPlannerHour" in data or "dayPlannerMinute" in data:
                updates[DAY_PLANNER_SCHEDULE_ID] = day_planner_schedule_expression(
                    int(data.get("dayPlannerHour", 0)),
                    int(data.get("dayPlannerMinute", 0)),
                )
            if "weekPlannerDay" in data:
                updates[WEEK_PLANNER_SCHEDULE_ID] = week_planner_schedule_expression(
                    str(data["weekPlannerDay"]),
                    int(data.get("weekPlannerHour", 0)),
                    int(data.get("weekPlannerMinute", 0)),
                )
            if "monthPlannerDay" in data:
                updates[MONTH_PLANNER_SCHEDULE_ID] = month_planner_schedule_expression(
                    int(data["monthPlannerDay"]),
                    int(data.get("monthPlannerHour", 0)),
                    int(data.get("monthPlannerMinute", 0)),
                )
            scheduler = getattr(self._controller.agent, "scheduler", None)
            for schedule_id, expression in updates.items():
                applied = bool(
                    scheduler
                    and scheduler.get_schedule(schedule_id)
                    and scheduler.update_schedule(schedule_id, schedule=expression)
                )
                if not applied:
                    result = update_scheduler_config(
                        {"schedule_updates": {schedule_id: {"schedule": expression}}}
                    )
                    if not result.get("success"):
                        raise RuntimeError(result.get("error", "Update failed"))
            await self._broadcast(
                {"type": "proactive_schedule_set", "data": {"success": True}}
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "proactive_schedule_set",
                    "data": {"success": False, "error": str(e)},
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # Memory Operation Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_memory_mode_get(self) -> None:
        """Get the current memory mode status."""
        result = get_memory_mode()

        await self._broadcast(
            {
                "type": "memory_mode_get",
                "data": {
                    "enabled": result.get("enabled", True),
                    "success": result.get("success", False),
                    "error": result.get("error"),
                },
            }
        )

    async def _handle_memory_mode_set(self, enabled: bool) -> None:
        """Set the memory mode on or off."""
        result = set_memory_mode(enabled)

        await self._broadcast(
            {
                "type": "memory_mode_set",
                "data": {
                    "enabled": result.get("enabled", enabled),
                    "success": result.get("success", False),
                    "error": result.get("error"),
                },
            }
        )

    async def _handle_memory_items_get(self) -> None:
        """Get all memory items from MEMORY.md."""
        result = get_memory_items()

        if result.get("success"):
            await self._broadcast(
                {
                    "type": "memory_items_get",
                    "data": {
                        "items": result.get("items", []),
                        "categories": result.get("categories", []),
                        "count": result.get("count", 0),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "memory_items_get",
                    "data": {
                        "items": [],
                        "categories": [],
                        "count": 0,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_memory_item_add(self, category: str, content: str) -> None:
        """Add a new memory item."""
        result = add_memory_item(category=category, content=content)

        if result.get("success"):
            # Update memory index after adding
            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "memory_item_add",
                    "data": {
                        "item": result.get("item"),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "memory_item_add",
                    "data": {
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_memory_item_update(
        self,
        item_id: str,
        category: str = None,
        content: str = None,
        superseded: bool = None,
    ) -> None:
        """Update an existing memory item."""
        result = update_memory_item(
            item_id=item_id,
            category=category,
            content=content,
            superseded=superseded,
        )

        if result.get("success"):
            # Update memory index after updating
            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "memory_item_update",
                    "data": {
                        "item": result.get("item"),
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "memory_item_update",
                    "data": {
                        "itemId": item_id,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_memory_item_remove(self, item_id: str) -> None:
        """Remove a memory item."""
        result = remove_memory_item(item_id=item_id)

        if result.get("success"):
            # Update memory index after removing
            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "memory_item_remove",
                    "data": {
                        "itemId": item_id,
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "memory_item_remove",
                    "data": {
                        "itemId": item_id,
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_memory_entity_remove(self, name: str) -> None:
        """Delete an entity from ENTITIES.md and push the rebuilt graph.

        The fresh graph rides in this reply (like the per-file index
        mutations) so the node disappears in one round-trip.
        """
        try:
            agent = self._controller.agent
            removed = await asyncio.to_thread(agent.memory_manager.remove_entity, name)
            data: Dict[str, Any] = {"success": removed, "name": name}
            if removed:
                data["graph"] = await self._memory_graph_snapshot()
            await self._broadcast({"type": "memory_entity_remove", "data": data})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_entity_remove",
                    "data": {"success": False, "name": name, "error": str(e)},
                }
            )

    async def _handle_memory_reset(self) -> None:
        """Reset memory: restore MEMORY.md + ENTITIES.md from template, clear
        unprocessed events, then FORCE-rebuild the index.

        Force rebuild (not incremental update) so every derived cache — the
        ChromaDB chunks, the graph, and the entity embedding collection — is
        reseeded from the reset markdown. An incremental update() would leave
        stale chunks and entity vectors behind.
        """
        result = reset_memory()

        if result.get("success"):
            clear_unprocessed_events()
            reset_entity_registry()

            agent = self._controller.agent
            if hasattr(agent, "memory_manager"):
                await asyncio.to_thread(agent.memory_manager.index_all, force=True)

            await self._broadcast(
                {
                    "type": "memory_reset",
                    "data": {
                        "success": True,
                    },
                }
            )
        else:
            await self._broadcast(
                {
                    "type": "memory_reset",
                    "data": {
                        "success": False,
                        "error": result.get("error", "Unknown error"),
                    },
                }
            )

    async def _handle_memory_stats_get(self) -> None:
        """Get memory statistics."""
        result = get_memory_stats()

        await self._broadcast(
            {
                "type": "memory_stats_get",
                "data": {
                    "stats": result if result.get("success") else {},
                    "success": result.get("success", False),
                    "error": result.get("error"),
                },
            }
        )

    async def _handle_memory_process_trigger(self) -> None:
        """Process now: start a memory run in a memory session of its own."""
        try:
            outcome = await self._controller.agent.start_memory_run("manual")
            errors = {
                "disabled": "memory_disabled",
                "running": "memory_processing_running",
                "empty": "memory_no_unprocessed_events",
            }
            if outcome in errors:
                data = {"success": False, "error": tui(errors[outcome])}
            else:
                data = {"success": True, "message": tui("memory_processing_started")}
            await self._broadcast({"type": "memory_process_trigger", "data": data})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_process_trigger",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_memory_process_stop(self) -> None:
        """Stop the memory run in flight (Settings > Memory's Stop)."""
        try:
            stopped = await self._controller.agent.stop_memory_run()
            data = {"success": True, "stopped": stopped}
        except Exception as e:
            data = {"success": False, "error": str(e)}
        await self._broadcast({"type": "memory_process_stop", "data": data})

    async def _handle_memory_schedule_get(self, ws=None) -> None:
        """Send the auto-processing schedule + threshold to the panel that
        asked. The panel polls this for the live "events waiting" count and
        the memory run's status (the run in flight, the last run's record),
        so it goes only to the requesting tab, not every connection."""
        try:
            agent = self._controller.agent
            task = agent.scheduler.get_schedule("memory-processing")
            if task is None:
                await self._send_to(
                    ws,
                    {
                        "type": "memory_schedule_get",
                        "data": {"success": False, "error": tui("schedule_not_found")},
                    },
                )
                return

            sched = task.schedule
            # Counts the events in every session's queue file: off the loop.
            unprocessed = await asyncio.to_thread(get_unprocessed_event_count)
            from app.ui_layer.settings.memory_settings import read_memory_run

            run = agent.memory_run_status()
            last_run = read_memory_run()
            await self._send_to(
                ws,
                {
                    "type": "memory_schedule_get",
                    "data": {
                        "success": True,
                        "schedule": {
                            "hour": (
                                sched.hour
                                if sched.hour is not None
                                else SCHEDULE_HOUR_DEFAULT
                            ),
                            "minute": sched.minute or SCHEDULE_MINUTE_DEFAULT,
                        },
                        "threshold": get_memory_processing_threshold(),
                        "threshold_max": get_memory_processing_threshold_max(),
                        "unprocessed": unprocessed,
                        "run": run,
                        "last_run": last_run,
                    },
                },
            )
        except Exception as e:
            await self._send_to(
                ws,
                {
                    "type": "memory_schedule_get",
                    "data": {"success": False, "error": str(e)},
                },
            )

    async def _handle_memory_schedule_set(self, data: dict) -> None:
        """Apply the daily auto-processing time + threshold from the panel.

        Auto-processing is daily by design; only the time of day and the
        threshold are configurable. Applied live via update_schedule
        (persists + reschedules next run).
        """
        try:
            agent = self._controller.agent
            set_memory_processing_threshold(
                int(data.get("threshold", PROCESSING_THRESHOLD_DEFAULT))
            )
            expr = memory_schedule_expression(
                hour=int(data.get("hour", SCHEDULE_HOUR_DEFAULT)),
                minute=int(data.get("minute", SCHEDULE_MINUTE_DEFAULT)),
            )
            agent.scheduler.update_schedule(
                "memory-processing", schedule=expr, enabled=True
            )
            await self._broadcast(
                {"type": "memory_schedule_set", "data": {"success": True}}
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_schedule_set",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _memory_graph_snapshot(self) -> dict:
        """Graph snapshot (nodes/edges) with the panel's pipeline stats folded in.

        Shared by _handle_memory_graph_get and the per-file index mutations so
        both push an identically shaped graph payload.
        """
        agent = self._controller.agent
        snapshot = await asyncio.to_thread(agent.memory_manager.graph_snapshot)
        stats = snapshot.get("stats", {})
        memory_stats = await asyncio.to_thread(get_memory_stats)
        if memory_stats.get("success"):
            stats["unprocessed_events"] = memory_stats.get("unprocessed_events", 0)
            stats["memory_item_count"] = memory_stats.get("total_items", 0)
        snapshot["stats"] = stats
        return snapshot

    async def _handle_memory_graph_get(self) -> None:
        """Send the memory graph snapshot (nodes/edges/stats) to the panel."""
        try:
            snapshot = await self._memory_graph_snapshot()

            await self._broadcast(
                {
                    "type": "memory_graph_get",
                    "data": {"success": True, "graph": snapshot},
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_graph_get",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_memory_indexed_files_get(self) -> None:
        """Send the indexed-files list and addable candidates."""
        try:
            agent = self._controller.agent
            # Both walk the disk: off the loop.
            files = await asyncio.to_thread(agent.memory_manager.get_index_files_info)
            candidates_result = await asyncio.to_thread(list_indexable_candidates)
            await self._broadcast(
                {
                    "type": "memory_indexed_files_get",
                    "data": {
                        "success": True,
                        "files": files,
                        "candidates": candidates_result.get("candidates", []),
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_indexed_files_get",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_memory_indexed_files_set(self, paths: list) -> None:
        """Replace the extra indexed-files list and re-index."""
        try:
            result = set_memory_indexed_files(paths)
            if not result.get("success"):
                await self._broadcast(
                    {
                        "type": "memory_indexed_files_set",
                        "data": {
                            "success": False,
                            "error": result.get("error", "Unknown error"),
                        },
                    }
                )
                return

            # Re-index so added files appear (and removed files drop out)
            # immediately rather than waiting for the file watcher.
            agent = self._controller.agent
            await asyncio.to_thread(agent.memory_manager.update)

            await self._broadcast(
                {
                    "type": "memory_indexed_files_set",
                    "data": {
                        "success": True,
                        "files": agent.memory_manager.get_index_files_info(),
                        "rejected": result.get("rejected", []),
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "memory_indexed_files_set",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_memory_index_file_mutate(self, op: str, path: str) -> None:
        """Add or remove a single indexed file and re-index.

        Additive per-file counterpart to _handle_memory_indexed_files_set.
        Each mutation reads the persisted list fresh, so simultaneous "+"
        clicks (processed serially by the WS loop) each add their own file
        instead of overwriting one another. The response echoes the path so
        the frontend clears only that file's spinner.
        """
        msg_type = f"memory_index_file_{op}"
        try:
            if op == "add":
                result = add_memory_indexed_file(path)
            else:
                result = remove_memory_indexed_file(path)

            if not result.get("success"):
                await self._broadcast(
                    {
                        "type": msg_type,
                        "data": {
                            "success": False,
                            "path": path,
                            "error": result.get("error", "Unknown error"),
                        },
                    }
                )
                return

            # Re-index so the added file appears (or removed file drops out)
            # immediately rather than waiting for the file watcher.
            agent = self._controller.agent
            await asyncio.to_thread(agent.memory_manager.update)

            # Push the fresh graph + file list INSIDE this completion broadcast.
            # The WS loop is serial, so if the panel replied by sending its own
            # memory_graph_get it would queue behind the other still-pending
            # index jobs and only refresh once they all finished. Piggy-backing
            # the snapshot here lets each file appear the moment it's indexed.
            candidates_result = list_indexable_candidates()
            await self._broadcast(
                {
                    "type": msg_type,
                    "data": {
                        "success": True,
                        "path": path,
                        "files": agent.memory_manager.get_index_files_info(),
                        "candidates": candidates_result.get("candidates", []),
                        "graph": await self._memory_graph_snapshot(),
                        "rejected": result.get("rejected", []),
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": msg_type,
                    "data": {"success": False, "path": path, "error": str(e)},
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # Model Settings Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_model_providers_get(self) -> None:
        """Get available model providers."""
        try:
            result = get_available_providers()
            await self._broadcast(
                {
                    "type": "model_providers_get",
                    "data": result,
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_providers_get",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_settings_get(self) -> None:
        """Get current model settings."""
        try:
            # Includes subscription status, which runs the Claude CLI.
            result = await asyncio.to_thread(get_model_settings)
            await self._broadcast(
                {
                    "type": "model_settings_get",
                    "data": result,
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_settings_get",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    def _model_change_lock(self) -> asyncio.Lock:
        """Order persistence, activation and rollbacks across all browser clients."""
        if not hasattr(self, "_model_settings_lock"):
            self._model_settings_lock = asyncio.Lock()
        return self._model_settings_lock

    def _subscription_request(self, provider: str) -> object:
        if not hasattr(self, "_subscription_requests"):
            self._subscription_requests = {}
        request = object()
        self._subscription_requests[provider] = request
        return request

    async def _handle_model_settings_update(self, data: Dict[str, Any]) -> None:
        """Update model settings.

        Validates API key presence before saving. Connection is tested only when
        credentials (API key or base URL) are actually changing, so that saving
        a model name or switching providers works even when the service is offline
        (e.g. Ollama not running).
        """
        try:
            new_provider = data.get("llmProvider")
            vlm_provider = data.get("vlmProvider")
            image_gen_provider = data.get("imageGenProvider")
            video_gen_provider = data.get("videoGenProvider")
            api_key = data.get("apiKey")
            provider_for_key = data.get("providerForKey")
            base_url = data.get("baseUrl")

            # Step 1: Validate API key presence before saving
            if new_provider:
                validation = validate_can_save(
                    llm_provider=new_provider,
                    vlm_provider=vlm_provider,
                    api_key=api_key,
                    provider_for_key=provider_for_key,
                )
                if not validation.get("can_save"):
                    errors = validation.get("errors", ["API key required"])
                    await self._broadcast(
                        {
                            "type": "model_settings_update",
                            "data": {
                                "success": False,
                                "error": "; ".join(errors),
                            },
                        }
                    )
                    return

            # Step 2: Test connection before saving — only when credentials are changing.
            # Mirror the frontend logic: skip the test when only model/provider name
            # changes so that saving works even if the service (e.g. Ollama) is offline.
            # Also skip when the user has a connected subscription for this provider:
            # the OAuth token has its own auth flow, and the connection-test path uses
            # a stored API key shape that wouldn't apply.
            aws_credentials_in = data.get("awsCredentials")
            credentials_changing = bool(api_key or base_url or aws_credentials_in)
            has_active_subscription = False
            if new_provider:
                try:
                    from craftos_integrations.llm_oauth.tokens import (
                        has_credential as _sub_has,
                    )

                    has_active_subscription = _sub_has(new_provider)
                except Exception:
                    pass
            if new_provider and credentials_changing and not has_active_subscription:
                # Determine the API key to test with
                test_api_key = api_key
                if not test_api_key and provider_for_key != new_provider:
                    # Use existing key from settings if not providing a new one
                    from app.config import get_api_key

                    test_api_key = get_api_key(new_provider)

                # Pass the model being saved so this test takes the same
                # chat-completion path (and reaches the same verdict) as the
                # frontend's test-before-save — with no model the tester
                # falls back to a different auth-only probe and the two can
                # contradict each other.
                test_result = await asyncio.to_thread(
                    test_connection,
                    provider=new_provider,
                    api_key=test_api_key,
                    base_url=base_url,
                    model=data.get("llmModel"),
                    aws_credentials=aws_credentials_in,
                )
                if not test_result.get("success"):
                    error_msg = test_result.get("error", "Connection test failed")
                    await self._broadcast(
                        {
                            "type": "model_settings_update",
                            "data": {
                                "success": False,
                                "error": f"Connection test failed: {error_msg}",
                            },
                        }
                    )
                    return

            async with self._model_change_lock():
                # Capture the current image-gen provider/model BEFORE saving, so a
                # failed reinitialize below can roll the persisted values back and
                # keep settings.json consistent with the still-live interface.
                prev_image_gen_provider = None
                prev_image_gen_model = None
                if image_gen_provider:
                    from app.config import (
                        get_image_gen_provider as _get_ig_provider,
                        get_image_gen_model as _get_ig_model,
                    )

                    prev_image_gen_provider = _get_ig_provider()
                    prev_image_gen_model = _get_ig_model()

                prev_video_gen_provider = None
                prev_video_gen_model = None
                if video_gen_provider:
                    from app.config import (
                        get_video_gen_provider as _get_vg_provider,
                        get_video_gen_model as _get_vg_model,
                    )

                    prev_video_gen_provider = _get_vg_provider()
                    prev_video_gen_model = _get_vg_model()

                # Step 3: Now save settings (validation and connection test passed)
                result = await asyncio.to_thread(
                    update_model_settings,
                    include_subscription_status=False,
                    llm_provider=new_provider,
                    vlm_provider=vlm_provider,
                    image_gen_provider=image_gen_provider,
                    video_gen_provider=video_gen_provider,
                    llm_model=data.get("llmModel"),
                    vlm_model=data.get("vlmModel"),
                    image_gen_model=data.get("imageGenModel"),
                    video_gen_model=data.get("videoGenModel"),
                    api_key=api_key,
                    provider_for_key=provider_for_key,
                    base_url=base_url,
                    provider_for_url=data.get("providerForUrl"),
                    aws_credentials=data.get("awsCredentials"),
                )

                # Reinitialize LLM/VLM with new provider settings
                if result.get("success") and new_provider:
                    try:
                        agent = self._controller.agent
                        agent.reinitialize_llm(new_provider)
                        logger.info(
                            f"[BROWSER] LLM reinitialized with provider: {new_provider}"
                        )
                    except Exception as e:
                        logger.warning(f"[BROWSER] Failed to reinitialize LLM: {e}")
                        result["warning"] = (
                            f"Settings saved but LLM reinitialization failed: {e}"
                        )

                # Reinitialize image gen interface when its provider changes.
                # Settings are already persisted above, and reinitialize_image_gen
                # only swaps the live interface on success — so if it fails (e.g.
                # the new provider has no API key) we must roll the saved image-gen
                # provider/model back to match the still-live interface. Otherwise
                # settings.json would advertise a provider the running interface
                # can't serve.
                if result.get("success") and image_gen_provider:
                    reinit_ok = False
                    try:
                        agent = self._controller.agent
                        reinit_ok = agent.reinitialize_image_gen(image_gen_provider)
                    except Exception as e:
                        logger.warning(
                            f"[BROWSER] Failed to reinitialize image gen: {e}"
                        )

                    if reinit_ok:
                        logger.info(
                            f"[BROWSER] Image gen reinitialized with provider: {image_gen_provider}"
                        )
                    else:
                        # Roll persisted image-gen settings back to the previous
                        # (still-live) values to avoid a settings/interface mismatch.
                        await asyncio.to_thread(
                            update_model_settings,
                            include_subscription_status=False,
                            image_gen_provider=prev_image_gen_provider,
                            image_gen_model=prev_image_gen_model,
                        )
                        msg = (
                            f"Image generation provider '{image_gen_provider}' could not be "
                            f"initialized — check its API key. Kept '{prev_image_gen_provider}'."
                        )
                        logger.warning(f"[BROWSER] {msg}")
                        result["warning"] = result.get("warning") or msg

                # Reinitialize video gen interface when its provider changes.
                # Mirrors the image gen pattern: roll back on reinit failure.
                if result.get("success") and video_gen_provider:
                    reinit_vid_ok = False
                    try:
                        agent = self._controller.agent
                        reinit_vid_ok = agent.reinitialize_video_gen(video_gen_provider)
                    except Exception as e:
                        logger.warning(
                            f"[BROWSER] Failed to reinitialize video gen: {e}"
                        )

                    if reinit_vid_ok:
                        logger.info(
                            f"[BROWSER] Video gen reinitialized with provider: {video_gen_provider}"
                        )
                    else:
                        await asyncio.to_thread(
                            update_model_settings,
                            include_subscription_status=False,
                            video_gen_provider=prev_video_gen_provider,
                            video_gen_model=prev_video_gen_model,
                        )
                        msg = (
                            f"Video generation provider '{video_gen_provider}' could not be "
                            f"initialized — check its API key. Kept '{prev_video_gen_provider}'."
                        )
                        logger.warning(f"[BROWSER] {msg}")
                        result["warning"] = result.get("warning") or msg

            # Status may invoke a slow CLI. Persistence and live activation are
            # already complete, so another Save can safely proceed meanwhile.
            if result.get("success"):
                current = await asyncio.to_thread(get_model_settings)
                result["subscription_oauth"] = current.get("subscription_oauth", {})

            async with self._model_change_lock():
                if result.get("success"):
                    # Another client may have saved while status was pending.
                    # Broadcast current saved values so a late response cannot
                    # move either client's selector back to an older provider.
                    current = await asyncio.to_thread(
                        get_model_settings, include_subscription_status=False
                    )
                    current.pop("subscription_oauth", None)
                    if current.get("success"):
                        result.update(current)
                await self._broadcast(
                    {
                        "type": "model_settings_update",
                        "data": result,
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_settings_update",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_api_key_remove(self, provider: str) -> None:
        """Delete a provider's stored API key.

        The LLM/VLM needs no reinit: remove_api_key refuses the active
        provider's only credential, so the active model is either another
        provider or signed in with a subscription, which the factory prefers
        over the key. Fallback providers re-check their key on every walk.
        Image and video generation hold the key in their live client, so they
        are rebuilt from the updated settings even when that leaves them
        without a credential.
        """
        try:
            async with self._model_change_lock():
                result = await asyncio.to_thread(remove_api_key, provider)
                if result.get("success"):
                    agent = self._controller.agent
                    if result.get("image_gen_provider") == provider:
                        try:
                            agent.reinitialize_image_gen(
                                provider, keep_live_on_failure=False
                            )
                        except Exception as e:
                            logger.warning(
                                f"[BROWSER] Image gen rebuild after {provider} "
                                f"API key removal failed: {e}"
                            )
                    if result.get("video_gen_provider") == provider:
                        try:
                            agent.reinitialize_video_gen(
                                provider, keep_live_on_failure=False
                            )
                        except Exception as e:
                            logger.warning(
                                f"[BROWSER] Video gen rebuild after {provider} "
                                f"API key removal failed: {e}"
                            )
            await self._broadcast(
                {
                    "type": "model_api_key_remove",
                    "data": {**result, "provider": provider},
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_api_key_remove",
                    "data": {"success": False, "provider": provider, "error": str(e)},
                }
            )

    async def _handle_model_connection_test(
        self,
        provider: str,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        aws_credentials: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Test connection to a model provider."""
        try:
            result = await asyncio.to_thread(
                test_connection,
                provider=provider,
                api_key=api_key,
                base_url=base_url,
                model=model,
                aws_credentials=aws_credentials,
            )
            await self._broadcast(
                {
                    "type": "model_connection_test",
                    "data": result,
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_connection_test",
                    "data": {
                        "success": False,
                        "message": tui("model_test_failed"),
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_validate_save(self, data: Dict[str, Any]) -> None:
        """Validate if model settings can be saved."""
        try:
            result = validate_can_save(
                llm_provider=data.get("llmProvider", "anthropic"),
                vlm_provider=data.get("vlmProvider"),
                api_key=data.get("apiKey"),
                provider_for_key=data.get("providerForKey"),
            )
            await self._broadcast(
                {
                    "type": "model_validate_save",
                    "data": result,
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_validate_save",
                    "data": {
                        "success": False,
                        "can_save": False,
                        "errors": [str(e)],
                    },
                }
            )

    async def _handle_ollama_models_get(self, base_url: Optional[str] = None) -> None:
        """Fetch available models from Ollama and broadcast to frontend."""
        try:
            if not base_url:
                settings_data = await asyncio.to_thread(get_model_settings)
                base_url = settings_data.get("base_urls", {}).get("remote")
            result = await asyncio.to_thread(get_ollama_models, base_url=base_url)
            await self._broadcast({"type": "ollama_models_get", "data": result})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "ollama_models_get",
                    "data": {"success": False, "models": [], "error": str(e)},
                }
            )

    async def _handle_provider_models_get(
        self,
        provider: str,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        """Fetch a provider's models via GET /v1/models and broadcast them.

        Wire-generic sibling of _handle_ollama_models_get; drives the model
        dropdown for the new cloud + local providers. Runs the blocking HTTP
        call off the event loop.
        """
        try:
            result = await asyncio.to_thread(
                get_provider_models, provider, base_url, api_key
            )
            # Echo the provider so the frontend can drop responses that
            # arrive after the user switched provider — an untagged late
            # response used to repopulate the model dropdown with another
            # provider's models.
            await self._broadcast(
                {
                    "type": "provider_models_get",
                    "data": {**result, "provider": provider},
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "provider_models_get",
                    "data": {
                        "success": False,
                        "models": [],
                        "error": str(e),
                        "provider": provider,
                    },
                }
            )

    async def _handle_openrouter_models_get(
        self,
        base_url: Optional[str] = None,
        force_refresh: bool = False,
    ) -> None:
        """Fetch the OpenRouter model catalog and broadcast it.

        The catalog is public (no auth) and large (~300 entries). The helper
        caches it in-process for 5 min; pass forceRefresh=True from the UI
        to bypass the cache.
        """
        try:
            from app.ui_layer.settings.openrouter_catalog import fetch_models

            result = await asyncio.to_thread(
                fetch_models, base_url, force_refresh=force_refresh
            )
            await self._broadcast({"type": "openrouter_models_get", "data": result})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "openrouter_models_get",
                    "data": {"success": False, "models": [], "error": str(e)},
                }
            )

    async def _handle_openrouter_credits_get(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        """Fetch the OpenRouter account credit balance for the configured key."""
        try:
            from app.ui_layer.settings.openrouter_catalog import fetch_credits

            result = await asyncio.to_thread(fetch_credits, api_key, base_url)
            await self._broadcast({"type": "openrouter_credits_get", "data": result})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "openrouter_credits_get",
                    "data": {"success": False, "error": str(e)},
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # Step Reasoning Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_decision_reasoning_get(self) -> None:
        """Get every provider's step reasoning setting."""
        try:
            from app.ui_layer.settings.model_settings import (
                get_decision_reasoning_settings,
            )

            result = get_decision_reasoning_settings()
            await self._broadcast({"type": "decision_reasoning_get", "data": result})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "decision_reasoning_get",
                    "data": {"success": False, "error": str(e)},
                }
            )

    async def _handle_decision_reasoning_set(self, data: Dict[str, Any]) -> None:
        """Turn step reasoning on or off for the provider chosen on the page."""
        try:
            from app.ui_layer.settings.model_settings import set_decision_reasoning

            result = set_decision_reasoning(
                str(data.get("provider") or ""), bool(data.get("enabled", False))
            )
            await self._broadcast({"type": "decision_reasoning_set", "data": result})
        except Exception as e:
            await self._broadcast(
                {
                    "type": "decision_reasoning_set",
                    "data": {"success": False, "error": str(e)},
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # Subscription OAuth Handlers (ChatGPT Plus/Pro, SuperGrok)
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_model_subscription_connect(self, provider: str) -> None:
        """Launch the OAuth flow for the given provider — opens the user's
        browser, waits for the loopback callback, saves the credential.

        We call ``connect_subscription_async`` directly rather than the sync
        wrapper because we're already inside the adapter's event loop —
        spinning a new loop with ``run_until_complete`` from inside a running
        loop raises ``RuntimeError``. Long-running because the user has to
        complete the browser sign-in; the frontend should show a spinner.

        On success, this handler also makes ``provider`` the active LLM
        provider using the same ``update_model_settings`` + ``reinitialize_llm``
        path that the manual Save flow uses — so "Sign in with X"
        implicitly = "use X" without a separate Save click. The newly-active
        provider is echoed back in ``active_provider`` so the frontend
        dropdown updates immediately.
        """
        request = self._subscription_request(provider)
        try:
            success, message = await connect_subscription_async(provider)
            active_provider = await self._activate_provider_via_settings(
                success, provider, request=request
            )
            # Claude's status runs its CLI, so keep it off the event loop.
            status_payload = await asyncio.to_thread(get_subscription_status, provider)
            await self._broadcast(
                {
                    "type": "model_subscription_connect",
                    "data": {
                        "success": success,
                        "provider": provider,
                        "message": message,
                        "status": status_payload,
                        "active_provider": active_provider,
                    },
                }
            )
        except Exception as e:
            logger.error(f"[BROWSER] subscription connect failed: {e}")
            await self._broadcast(
                {
                    "type": "model_subscription_connect",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _activate_provider_via_settings(
        self, connect_success: bool, provider: str, *, request: object = None
    ) -> Optional[str]:
        """Reuse the manual-Save path to make ``provider`` the active LLM.

        Wraps the exact same two calls the model_settings_update handler
        makes — ``update_model_settings(llm_provider=provider)`` persists
        the switch to settings.json and clears model overrides, then
        ``agent.reinitialize_llm(provider)`` rebuilds the live LLM
        interface. Returns the provider name that was successfully
        activated so the caller can echo it to the frontend, or ``None``
        if either the connect itself failed or reinit raised.
        """
        if not connect_success:
            return None
        try:
            async with self._model_change_lock():
                if (
                    request is not None
                    and self._subscription_requests.get(provider) is not request
                ):
                    return None
                result = await asyncio.to_thread(
                    update_model_settings,
                    llm_provider=provider,
                    include_subscription_status=False,
                )
                if not result.get("success"):
                    return None
                self._controller.agent.reinitialize_llm(provider)
                logger.info(f"[BROWSER] LLM reinitialized with provider: {provider}")
                return provider
        except Exception as e:
            logger.warning(
                f"[BROWSER] Failed to activate provider {provider} after "
                f"subscription connect: {e}"
            )
            return None

    async def _handle_model_subscription_disconnect(self, provider: str) -> None:
        """Remove stored OAuth credentials for the given provider.

        If the disconnected provider is the active LLM, the live interface
        still holds a client authenticated with the (now deleted) OAuth
        bearer, so every call would keep failing with "The OAuth2 access
        token could not be validated" until an app restart. Reinitialize so
        the factory rebuilds the client — falling back to the stored API key
        now that the subscription credential is gone.
        """
        self._subscription_request(provider)
        try:
            async with self._model_change_lock():
                success, message = await asyncio.to_thread(
                    disconnect_subscription, provider
                )
                warning = None
                if success:
                    try:
                        from app.ui_layer.settings.provider_settings import (
                            get_current_provider,
                        )

                        if get_current_provider() == provider:
                            self._controller.agent.reinitialize_llm(provider)
                            logger.info(
                                f"[BROWSER] LLM reinitialized with provider {provider} "
                                "after subscription disconnect (API-key mode)"
                            )
                    except Exception as e:
                        logger.warning(
                            f"[BROWSER] LLM reinit after {provider} subscription "
                            f"disconnect failed: {e}"
                        )
                        warning = (
                            "Subscription disconnected, but the model could not be "
                            f"reinitialized: {e}"
                        )
            await self._broadcast(
                {
                    "type": "model_subscription_disconnect",
                    "data": {
                        "success": success,
                        "provider": provider,
                        "message": message,
                        "warning": warning,
                        "status": await asyncio.to_thread(
                            get_subscription_status, provider
                        ),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[BROWSER] subscription disconnect failed: {e}")
            await self._broadcast(
                {
                    "type": "model_subscription_disconnect",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_subscription_status(self, provider: str) -> None:
        """Return current connection status for a given provider."""
        try:
            status_payload = await asyncio.to_thread(get_subscription_status, provider)
            await self._broadcast(
                {
                    "type": "model_subscription_status",
                    "data": {
                        "success": True,
                        "provider": provider,
                        "status": status_payload,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "model_subscription_status",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_subscription_setup(self, provider: str) -> None:
        """Install or update the CLI a subscription sign-in runs through.

        Offered when status reports a ``setup`` step (Claude Code missing or
        too old for ``claude auth``). Blocks for the download, so it runs off
        the event loop; the refreshed status clears the step once it is done.
        """
        try:
            success, message = await asyncio.to_thread(setup_subscription, provider)
            await self._broadcast(
                {
                    "type": "model_subscription_setup",
                    "data": {
                        "success": success,
                        "provider": provider,
                        "message": message,
                        "status": await asyncio.to_thread(
                            get_subscription_status, provider
                        ),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[BROWSER] subscription setup failed: {e}")
            await self._broadcast(
                {
                    "type": "model_subscription_setup",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_subscription_prepare(self, provider: str) -> None:
        """Open the OAuth browser for paste-back flow. Returns auth URL +
        attempt_id without waiting for loopback — the user will paste the
        code shown on the provider's page into a textbox to finalize."""
        try:
            success, info = await prepare_subscription_async(provider)
            payload = {
                "success": success,
                "provider": provider,
            }
            if success:
                payload["auth_url"] = info.get("auth_url", "")
                payload["attempt_id"] = info.get("attempt_id", "")
            else:
                payload["error"] = info.get("error", "Unknown error")
            await self._broadcast(
                {"type": "model_subscription_prepare", "data": payload}
            )
        except Exception as e:
            logger.error(f"[BROWSER] subscription prepare failed: {e}")
            await self._broadcast(
                {
                    "type": "model_subscription_prepare",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    async def _handle_model_subscription_complete(
        self, provider: str, code: str, attempt_id: Optional[str]
    ) -> None:
        """Finalize the paste-back flow: exchange the user-pasted code for tokens.

        On success, activates ``provider`` as the current LLM the same way
        ``_handle_model_subscription_connect`` does — see
        ``_activate_provider_via_settings``.
        """
        request = self._subscription_request(provider)
        try:
            success, message = await asyncio.to_thread(
                complete_subscription, provider, code, attempt_id
            )
            active_provider = await self._activate_provider_via_settings(
                success, provider, request=request
            )
            await self._broadcast(
                {
                    "type": "model_subscription_complete",
                    "data": {
                        "success": success,
                        "provider": provider,
                        "message": message,
                        "status": await asyncio.to_thread(
                            get_subscription_status, provider
                        ),
                        "active_provider": active_provider,
                    },
                }
            )
        except Exception as e:
            logger.error(f"[BROWSER] subscription complete failed: {e}")
            await self._broadcast(
                {
                    "type": "model_subscription_complete",
                    "data": {
                        "success": False,
                        "provider": provider,
                        "error": str(e),
                    },
                }
            )

    # ─────────────────────────────────────────────────────────────────────
    # MCP Settings Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_mcp_list(self) -> None:
        """Get list of configured MCP servers, with their live connection
        status. Carries no env or header values (see mcp_settings)."""
        try:
            servers = list_mcp_servers()
            try:
                from app.mcp import mcp_client

                live = mcp_client.get_status().get("servers", {})
            except Exception:
                mcp_client, live = None, {}
            for server in servers:
                state = live.get(server.get("name"))
                server["sign_in"] = (
                    mcp_client.sign_in_state(server.get("name"))
                    if mcp_client is not None
                    else "none"
                )
                server["status"] = (
                    {
                        "connected": bool(state.get("connected")),
                        "error": state.get("error"),
                        "tool_count": state.get("tool_count", 0),
                    }
                    if state
                    else None
                )
            await self._broadcast(
                {
                    "type": "mcp_list",
                    "data": {
                        "success": True,
                        "servers": servers,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_list",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_mcp_enable(self, name: str) -> None:
        """Enable an MCP server."""
        try:
            success, message = enable_mcp_server(name)
            await self._broadcast(
                {
                    "type": "mcp_enable",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list, and again once the reconnect is done.
            if success:
                await self._handle_mcp_list()
                self._schedule_mcp_refresh()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_enable",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_mcp_sign_in(self, name: str) -> None:
        """Open a server's sign-in page and connect the server afterwards."""
        signed_in, to_do = await self.mcp_sign_in(name)
        await self._broadcast(
            {
                "type": "mcp_sign_in",
                "data": {
                    "success": signed_in is True,
                    "cancelled": signed_in is None,
                    "to_do": to_do,
                    "name": name,
                },
            }
        )

    async def mcp_sign_in(self, name: str) -> Tuple[Optional[bool], str]:
        """Sign the user in to an MCP server in the browser. Returns whether
        it worked, None when it was cancelled, and what the user has to do
        first when trying again would not help ("" otherwise). Asked again
        for the same server, it starts over with a new page."""
        from agent_core.core.impl.mcp.oauth import SignInSetupNeeded
        from app.mcp import mcp_client

        self._cancel_mcp_sign_in(name)
        task = asyncio.create_task(mcp_client.sign_in(name))
        self._mcp_sign_ins[name] = task
        try:
            await task
        except asyncio.CancelledError:
            return None, ""
        except Exception as e:
            logger.warning(f"[MCP] Sign-in to '{name}' failed: {e}")
            return False, str(e) if isinstance(e, SignInSetupNeeded) else ""
        finally:
            if self._mcp_sign_ins.get(name) is task:
                del self._mcp_sign_ins[name]
        self._schedule_mcp_refresh()
        return True, ""

    def _cancel_mcp_sign_in(self, name: str) -> None:
        task = self._mcp_sign_ins.pop(name, None)
        if task is not None:
            task.cancel()

    async def _handle_mcp_sign_out(self, name: str) -> None:
        """Forget a server's tokens; it then waits for a new sign-in."""
        from app.mcp import mcp_client

        try:
            await mcp_client.sign_out(name)
        except Exception as e:
            logger.warning(f"[MCP] Sign-out of '{name}' failed: {e}")
        self._schedule_mcp_refresh()

    async def _handle_mcp_disable(self, name: str) -> None:
        """Disable an MCP server."""
        try:
            success, message = disable_mcp_server(name)
            await self._broadcast(
                {
                    "type": "mcp_disable",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list, and again once the reconnect is done.
            if success:
                await self._handle_mcp_list()
                self._schedule_mcp_refresh()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_disable",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_mcp_remove(self, name: str) -> None:
        """Remove an MCP server."""
        try:
            success, message = remove_mcp_server(name)
            await self._broadcast(
                {
                    "type": "mcp_remove",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list, and again once the reconnect is done.
            if success:
                await self._handle_mcp_list()
                self._schedule_mcp_refresh()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_remove",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_mcp_add_json(self, name: str, config: str) -> None:
        """Add an MCP server from JSON configuration."""
        try:
            success, message = add_mcp_server_from_json(name, config)
            await self._broadcast(
                {
                    "type": "mcp_add_json",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list, and again once the reconnect is done.
            if success:
                await self._handle_mcp_list()
                self._schedule_mcp_refresh()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_add_json",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_mcp_update_env(
        self, name: str, env_key: str, env_value: str
    ) -> None:
        """Update an environment variable for an MCP server."""
        try:
            success, message = update_mcp_server_env(name, env_key, env_value)
            await self._broadcast(
                {
                    "type": "mcp_update_env",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                        "key": env_key,
                    },
                }
            )
            # Refresh the list to show updated env status
            if success:
                await self._handle_mcp_list()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "mcp_update_env",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                        "key": env_key,
                    },
                }
            )

    async def _handle_mcp_save_server(self, form: Any, create: bool) -> None:
        """Add or edit a server from the settings form. Uses the same
        validation as the JSON file; secrets are write-only (see
        mcp_settings.save_mcp_server)."""
        name = form.get("name", "") if isinstance(form, dict) else ""
        if not isinstance(form, dict):
            success, message = False, "Invalid server form"
        else:
            try:
                success, message = save_mcp_server(form, create=bool(create))
            except Exception as e:
                logger.error(f"[MCP] Saving server '{name}' failed: {type(e).__name__}")
                success, message = False, "Could not save the server"
        await self._broadcast(
            {
                "type": "mcp_save_server",
                "data": {"success": success, "message": message, "name": name},
            }
        )
        if success:
            await self._handle_mcp_list()
            self._schedule_mcp_refresh()

    def _schedule_mcp_refresh(self) -> None:
        """Apply a settings change (save, enable, disable, remove, add from
        JSON) now instead of waiting for the file watcher, and push the list
        again once the connection result is known, so the status line is not
        stale. The watcher's own reload then finds nothing to change."""
        try:
            from app.mcp import mcp_client
        except Exception:
            return
        if mcp_client.config is None:
            return  # MCP is not running in this process

        mcp_loop = mcp_client.event_loop
        if mcp_loop is asyncio.get_running_loop():
            mcp_loop = None

        async def refresh() -> None:
            try:
                if mcp_loop is not None:
                    # MCP connections belong to the client's loop; never
                    # touch them from another one. The list is still sent
                    # from this loop once the reload there is done.
                    await asyncio.wrap_future(
                        asyncio.run_coroutine_threadsafe(mcp_client.reload(), mcp_loop)
                    )
                else:
                    await mcp_client.reload()
            except Exception as e:
                logger.warning(
                    f"[MCP] Reload after settings change failed: {type(e).__name__}"
                )
            await self._handle_mcp_list()

        task = asyncio.create_task(refresh())
        self._mcp_refresh_tasks.add(task)
        task.add_done_callback(self._mcp_refresh_tasks.discard)

    # ─────────────────────────────────────────────────────────────────────
    # Skill Settings Handlers
    # ─────────────────────────────────────────────────────────────────────

    async def _handle_command_list(self) -> None:
        """Get list of registered non-skill slash commands for autocomplete."""
        try:
            from app.ui_layer.commands.builtin.skill_invoke import SkillInvokeCommand

            cmds = self._controller.command_registry.list_commands(include_hidden=False)
            commands = [
                {"name": c.name.lstrip("/"), "description": c.description}
                for c in cmds
                if not isinstance(c, SkillInvokeCommand)
            ]
            await self._broadcast(
                {
                    "type": "command_list",
                    "data": {
                        "success": True,
                        "commands": commands,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "command_list",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "commands": [],
                    },
                }
            )

    async def _handle_skill_list(self) -> None:
        """Get list of all skills."""
        try:
            skills = list_skills()
            # Calculate stats
            total = len(skills)
            enabled = sum(1 for s in skills if s.get("enabled", True))

            await self._broadcast(
                {
                    "type": "skill_list",
                    "data": {
                        "success": True,
                        "skills": skills,
                        "total": total,
                        "enabled": enabled,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_list",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "skills": [],
                        "total": 0,
                        "enabled": 0,
                    },
                }
            )

    async def _handle_skill_info(self, name: str) -> None:
        """Get detailed info about a skill."""
        try:
            info = get_skill_info(name)
            if info:
                await self._broadcast(
                    {
                        "type": "skill_info",
                        "data": {
                            "success": True,
                            "name": name,
                            "skill": info,
                        },
                    }
                )
            else:
                await self._broadcast(
                    {
                        "type": "skill_info",
                        "data": {
                            "success": False,
                            "error": f"Skill '{name}' not found",
                            "name": name,
                        },
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_info",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_enable(self, name: str) -> None:
        """Enable a skill."""
        try:
            success, message = enable_skill(name)
            await self._broadcast(
                {
                    "type": "skill_enable",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list and sync skill commands
            if success:
                await self._handle_skill_list()
                self._controller.sync_skill_commands()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_enable",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_disable(self, name: str) -> None:
        """Disable a skill."""
        try:
            success, message = disable_skill(name)
            await self._broadcast(
                {
                    "type": "skill_disable",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list and sync skill commands
            if success:
                await self._handle_skill_list()
                self._controller.sync_skill_commands()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_disable",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_reload(self) -> None:
        """Reload skills from disk."""
        try:
            success, message = reload_skills()
            await self._broadcast(
                {
                    "type": "skill_reload",
                    "data": {
                        "success": success,
                        "message": message,
                    },
                }
            )
            # Refresh the list and sync skill commands
            if success:
                await self._handle_skill_list()
                self._controller.sync_skill_commands()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_reload",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_skill_run(
        self, name: str, args_text: str = "", session_id: str = "main"
    ) -> None:
        """Run a skill by invoking it through the controller."""
        try:
            await self._controller.invoke_skill(
                name, args_text, self._adapter_id, session_id=session_id
            )
            await self._broadcast(
                {
                    "type": "skill_run",
                    "data": {
                        "success": True,
                        "name": name,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_run",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_install(
        self, source: str, *, override_scan: bool = False
    ) -> None:
        """Install a skill from path or git URL. ``override_scan``: the user
        chose to install it although the security scan blocks it."""
        try:
            # Check if it's a git URL
            if source.startswith("http") or source.startswith("git@"):
                install = install_skill_from_git
            else:
                install = install_skill_from_path
            # Clone/copy in a thread; the skill registry reload stays on the
            # loop, where the agent reads that registry.
            success, message = await asyncio.to_thread(
                install, source, reload=False, override_scan=override_scan
            )
            if success:
                reload_skills()

            from app.security.skill_scan import BLOCKED_PREFIX

            await self._broadcast(
                {
                    "type": "skill_install",
                    "data": {
                        "success": success,
                        "message": message,
                        "source": source,
                        # The scan refused it: the page offers "Install anyway".
                        "blocked_by_scan": not success
                        and message.startswith(BLOCKED_PREFIX),
                    },
                }
            )
            # Refresh the list
            if success:
                await self._handle_skill_list()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_install",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "source": source,
                    },
                }
            )

    async def _handle_skill_create(
        self, name: str, description: str, content: str = ""
    ) -> None:
        """Create a new skill scaffold."""
        try:
            success, message = create_skill_scaffold(
                name, description, content if content else None
            )
            await self._broadcast(
                {
                    "type": "skill_create",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list
            if success:
                await self._handle_skill_list()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_create",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_template(self, name: str, description: str) -> None:
        """Get a skill template for the given name and description."""
        try:
            template = get_skill_template(name or "my-skill", description)
            await self._broadcast(
                {
                    "type": "skill_template",
                    "data": {
                        "success": True,
                        "template": template,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_template",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_skill_remove(self, name: str) -> None:
        """Remove a skill."""
        try:
            success, message = remove_skill(name)
            await self._broadcast(
                {
                    "type": "skill_remove",
                    "data": {
                        "success": success,
                        "message": message,
                        "name": name,
                    },
                }
            )
            # Refresh the list
            if success:
                await self._handle_skill_list()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_remove",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "name": name,
                    },
                }
            )

    async def _handle_skill_dirs(self) -> None:
        """Get skill search directories."""
        try:
            dirs = get_skill_search_directories()
            await self._broadcast(
                {
                    "type": "skill_dirs",
                    "data": {
                        "success": True,
                        "directories": dirs,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "skill_dirs",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "directories": [],
                    },
                }
            )

    # =====================
    # Integration Handlers
    # =====================

    async def _handle_integration_list(self) -> None:
        """Get list of all integrations with status.

        Uses the v2-merged list: multi-account providers source ``connected``
        and ``accounts`` from the IntegrationSystem (the credential
        file is never written, so the status path
        reports them as disconnected — issue seen with youtube/notion).
        """
        try:
            from app.data.action.integrations._helpers import (
                list_integrations_merged_async,
            )

            integrations = await list_integrations_merged_async()
            # Calculate stats
            total = len(integrations)
            connected = sum(1 for i in integrations if i.get("connected", False))

            await self._broadcast(
                {
                    "type": "integration_list",
                    "data": {
                        "success": True,
                        "integrations": integrations,
                        "total": total,
                        "connected": connected,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_list",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "integrations": [],
                        "total": 0,
                        "connected": 0,
                    },
                }
            )

    # ── multi-account integration helpers ──────────────────────

    @staticmethod
    def _system_for(integration_id: str):
        """Return the IntegrationSystem when it knows this provider id.

        Returns None only for an unknown id or a failed bootstrap. Every
        shipped integration has a provider, so None means the request cannot
        be served — there is no legacy path to fall back to.
        """
        try:
            from app.integrations import get_system

            system = get_system()
            if system.registry.get(integration_id) is not None:
                return system
        except Exception as e:
            # Loud on purpose: with the control plane gone this is no
            # longer a degrade to a lesser UI — it is a hard failure of every
            # connect/disconnect/account operation. Never let it hide.
            logger.error(
                f"[INTEGRATIONS] integration-system bootstrap/lookup failed for "
                f"{integration_id}; integration operations will fail: {e!r}"
            )
        return None

    @staticmethod
    def _accounts_payload(accounts, integration_id: str = "") -> List[Dict[str, Any]]:
        """Serialize AccountInfo objects into the wire shape. whatsapp_web
        rows gain ``sessionState`` (relink CTA / reconnect notice)."""
        try:
            from app.data.action.integrations._helpers import accounts_payload

            return accounts_payload(accounts, integration_id)
        except Exception:
            return [
                {
                    "identity": a.identity,
                    "alias": a.alias,
                    "isPrimary": a.is_primary,
                    "listen": a.listen,
                }
                for a in accounts
            ]

    def _current_accounts(self, integration_id: str) -> Optional[List[Dict[str, Any]]]:
        """Best-effort current account list for error payloads.

        Returns None (NOT []) when the list can't be fetched: the frontend
        treats a present ``accounts`` array as the authoritative state and
        prunes its staged edits against it, so a fabricated empty list would
        blank the Manage modal and silently discard the user's unsaved
        edits. Callers must OMIT the ``accounts`` key when this is None.
        """
        try:
            system = self._system_for(integration_id)
            if system is not None:
                return self._accounts_payload(
                    system.list_accounts(integration_id), integration_id
                )
        except Exception:
            pass
        return None

    @staticmethod
    def _with_accounts(
        data: Dict[str, Any], accounts: Optional[List[Dict[str, Any]]]
    ) -> Dict[str, Any]:
        """Attach ``accounts`` only when a real list is available."""
        if accounts is not None:
            data["accounts"] = accounts
        return data

    async def _handle_integration_info(self, integration_id: str) -> None:
        """Get detailed info about an integration.

        Metadata comes from the provider registry; connection state and
        accounts come from the IntegrationSystem — every integration is
        multi-account now, so the old ``handler.status()`` text-scraping path
        is gone. A missing top-level ``accounts`` key tells the frontend the
        account list couldn't be loaded (it renders a reload hint, never fake
        rows).
        """
        try:
            from craftos_integrations import get_metadata

            info = get_metadata(integration_id)
            if info:
                managed_accounts: Optional[List[Dict[str, Any]]] = None
                try:
                    system = self._system_for(integration_id)
                    if system is not None:
                        managed_accounts = self._accounts_payload(
                            system.list_accounts(integration_id), integration_id
                        )
                except Exception as e:
                    logger.error(
                        f"[INTEGRATIONS] accounts for {integration_id} "
                        f"unavailable, Manage modal shows reload hint: {e!r}"
                    )
                info["connected"] = bool(managed_accounts)
                info["accounts"] = managed_accounts or []
                data: Dict[str, Any] = {
                    "success": True,
                    "id": integration_id,
                    "integration": info,
                }
                if managed_accounts is not None:
                    data["accounts"] = managed_accounts
                await self._broadcast(
                    {
                        "type": "integration_info",
                        "data": data,
                    }
                )
            else:
                await self._broadcast(
                    {
                        "type": "integration_info",
                        "data": {
                            "success": False,
                            "error": f"Integration '{integration_id}' not found",
                            "id": integration_id,
                        },
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_info",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "id": integration_id,
                    },
                }
            )

    def _notify_agent_integration_event(self, message: str) -> None:
        """Record a UI-initiated integration change in the agent's event stream.

        Connect/disconnect from the settings page happens outside any agent
        run, so without this the agent keeps answering from stale connection
        state until an action fails.
        """
        try:
            from agent_core.core.event_stream.event import EventType

            agent = self._controller.agent
            if agent and agent.event_stream_manager:
                agent.event_stream_manager.log(
                    "system",
                    message,
                    event_type=EventType.SYSTEM,
                    display_message=message,
                    task_id="main",
                )
                agent.state_manager.bump_event_stream()
        except Exception as e:
            logger.debug(f"integration event-stream notify failed: {e}")

    async def _handle_integration_connect_token(
        self, integration_id: str, credentials: Dict[str, str]
    ) -> None:
        """Connect an integration using token/credentials.

        multi-account providers (notion/hubspot/slack manual tokens) validate the token
        the same way the handler login does, then store through the
        IntegrationSystem — never the single-account save.
        """
        try:
            system = self._system_for(integration_id)
            if system is None:
                success, message = (
                    False,
                    tui("integration_unknown", integration_id=integration_id),
                )
            else:
                from app.data.action.integrations._helpers import system_connect_token

                success, message = await asyncio.to_thread(
                    system_connect_token, system, integration_id, credentials
                )
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": success,
                        "message": message,
                        "id": integration_id,
                    },
                }
            )
            # Refresh the list on success (listeners reconcile on account change)
            if success:
                self._notify_agent_integration_event(
                    f"User connected integration '{integration_id}' from the "
                    f"settings page. {message}"
                )
                await self._handle_integration_list()
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "id": integration_id,
                    },
                }
            )

    async def _handle_integration_connect_oauth(self, integration_id: str) -> None:
        """Start OAuth flow for an integration (non-blocking)."""
        # Cancel any existing OAuth task for this integration
        if integration_id in self._oauth_tasks:
            self._oauth_tasks[integration_id].cancel()

        # Run OAuth in background task so WebSocket message loop stays responsive
        task = asyncio.create_task(self._run_oauth_flow(integration_id))
        self._oauth_tasks[integration_id] = task

    async def _run_oauth_flow(self, integration_id: str) -> None:
        """Execute OAuth flow and broadcast result (runs as background task).

        multi-account providers route through ``IntegrationSystem.add_account`` (the
        multi-account OAuth flow); the broadcast keeps the
        ``integration_connect_result`` shape so the frontend needs no
        changes.
        """
        try:
            system = self._system_for(integration_id)
            if system is None:
                success, message = (
                    False,
                    tui("integration_unknown", integration_id=integration_id),
                )
            else:
                success, message, _accounts = await system.add_account(integration_id)
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": success,
                        "message": message,
                        "id": integration_id,
                    },
                }
            )
            # Refresh the list on success (listeners reconcile on account change)
            if success:
                self._notify_agent_integration_event(
                    f"User connected integration '{integration_id}' from the "
                    f"settings page. {message}"
                )
                await self._handle_integration_list()
        except asyncio.CancelledError:
            # OAuth was cancelled by user closing the modal
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": False,
                        "message": tui("integration_oauth_cancelled"),
                        "id": integration_id,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "id": integration_id,
                    },
                }
            )
        finally:
            self._oauth_tasks.pop(integration_id, None)

    async def _handle_integration_connect_interactive(
        self, integration_id: str
    ) -> None:
        """Connect an integration using interactive flow (non-blocking)."""
        # Cancel any existing interactive task for this integration
        if integration_id in self._oauth_tasks:
            self._oauth_tasks[integration_id].cancel()

        # Run interactive flow in background task so WebSocket message loop stays responsive
        task = asyncio.create_task(self._run_interactive_flow(integration_id))
        self._oauth_tasks[integration_id] = task

    async def _run_interactive_flow(self, integration_id: str) -> None:
        """Execute interactive flow and broadcast result (runs as background task).

        QR-login providers have their own message set (``integration_qr_*``)
        that the settings page drives directly; this path exists for any
        other integration declaring interactive auth, of which there are
        currently none.
        """
        try:
            from app.integrations import qr_login_provider, qr_login_start

            if qr_login_provider(integration_id) is not None:
                result = await qr_login_start(integration_id)
                success = bool(result.get("success"))
                message = result.get(
                    "message", "Use the QR panel to finish connecting."
                )
            else:
                success, message = (
                    False,
                    f"No interactive connect flow is implemented for {integration_id}.",
                )
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": success,
                        "message": message,
                        "id": integration_id,
                    },
                }
            )
            # Refresh the list on success (listeners reconcile on account change)
            if success:
                self._notify_agent_integration_event(
                    f"User connected integration '{integration_id}' from the "
                    f"settings page. {message}"
                )
                await self._handle_integration_list()
        except asyncio.CancelledError:
            # Interactive flow was cancelled by user closing the modal
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": False,
                        "message": tui("integration_connection_cancelled"),
                        "id": integration_id,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_connect_result",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "id": integration_id,
                    },
                }
            )
        finally:
            self._oauth_tasks.pop(integration_id, None)

    async def _handle_integration_connect_cancel(self, integration_id: str) -> None:
        """Cancel an in-progress OAuth/interactive flow."""
        if integration_id in self._oauth_tasks:
            self._oauth_tasks[integration_id].cancel()
            # Result will be broadcast by the cancelled task's CancelledError handler

    async def _handle_integration_disconnect(
        self,
        integration_id: str,
        account_id: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> None:
        """Disconnect an integration account.

        Heavy teardown (e.g. WhatsApp bridge ``client.destroy()``) can take
        20+ seconds. We don't want the WS message handler blocked on it —
        the frontend would show stale "connected" state until the teardown
        finishes. So we run the disconnect in a background task and let
        this handler return immediately.

        For providers known to the integrations system:
        - with ``account_id``: remove just that account via the integration
          system.
        - without ``account_id``: remove ALL accounts, then delete any stray
          remaining account state.
        """

        async def _do_disconnect() -> None:
            try:
                system = self._system_for(integration_id)

                if system is not None and account_id:
                    # Targeted removal — handled entirely by the integration
                    # system. Platform teardown (whatsapp_web: server-side
                    # logout + bridge stop + session-dir delete) runs FIRST,
                    # while the account still exists — record removal
                    # triggers a listener reconcile that would race a
                    # trailing teardown on the same bridge.
                    try:
                        from app.data.action.integrations._helpers import (
                            platform_teardown_accounts_async,
                        )

                        identity = await asyncio.to_thread(
                            system.resolve, integration_id, account_id
                        )
                        await platform_teardown_accounts_async(
                            integration_id, [identity]
                        )
                        await asyncio.to_thread(
                            system.remove_account, integration_id, identity
                        )
                        success, message = (
                            True,
                            f"Removed account '{identity}' from {integration_id}",
                        )
                    except Exception as e:
                        success, message = False, str(e)
                    await self._broadcast(
                        {
                            "type": "integration_disconnect_result",
                            "data": self._with_accounts(
                                {
                                    "success": success,
                                    "message": message,
                                    "id": integration_id,
                                    "requestId": request_id,
                                },
                                self._current_accounts(integration_id),
                            ),
                        }
                    )
                    if success:
                        self._notify_agent_integration_event(
                            f"User disconnected account '{account_id}' of "
                            f"integration '{integration_id}' from the settings page."
                        )
                        await self._handle_integration_list()
                    return

                removed: list[str] = []
                if system is not None:
                    # Disconnect-all: drop every account.
                    # Platform teardown before each record removal — same
                    # ordering rationale as the targeted path above.
                    try:
                        from app.data.action.integrations._helpers import (
                            platform_teardown_accounts_async,
                        )

                        for account in await asyncio.to_thread(
                            system.list_accounts, integration_id
                        ):
                            try:
                                await platform_teardown_accounts_async(
                                    integration_id, [account.identity]
                                )
                                await asyncio.to_thread(
                                    system.remove_account,
                                    integration_id,
                                    account.identity,
                                )
                                removed.append(account.identity)
                            except Exception as e:
                                logger.warning(
                                    f"remove_account {integration_id}/"
                                    f"{account.identity} failed: {e}"
                                )
                    except Exception as e:
                        logger.warning(
                            f"disconnect-all for {integration_id} failed: {e}"
                        )

                if removed:
                    success = True
                    message = (
                        f"Disconnected {integration_id}: removed "
                        f"{len(removed)} account(s) ({', '.join(removed)})"
                    )
                else:
                    success = False
                    message = f"{integration_id} is not connected."
                await self._broadcast(
                    {
                        "type": "integration_disconnect_result",
                        "data": {
                            "success": success,
                            "message": message,
                            "error": None if success else message,
                            "id": integration_id,
                            "requestId": request_id,
                        },
                    }
                )
                if success:
                    self._notify_agent_integration_event(
                        f"User disconnected integration '{integration_id}' "
                        f"(all accounts) from the settings page."
                    )
                # Always reconcile the list — the frontend flipped the row
                # optimistically and needs the authoritative state either way.
                await self._handle_integration_list()
            except Exception as e:
                await self._broadcast(
                    {
                        "type": "integration_disconnect_result",
                        "data": {
                            "success": False,
                            "error": str(e),
                            "id": integration_id,
                            "requestId": request_id,
                        },
                    }
                )

        asyncio.create_task(_do_disconnect())

    async def _handle_integration_accounts_add(
        self, integration_id: str, request_id: Optional[str] = None
    ) -> None:
        """Add another account to a multi-account integration (real OAuth — the browser
        opens and the flow may take minutes). Runs as a background task so
        the WS message loop stays responsive, mirroring the OAuth
        connect handlers. Result is broadcast as
        ``integration_accounts_add_result``; the frontend correlates via
        ``requestId``.
        """
        # Cancel any in-flight connect/add flow for this integration.
        if integration_id in self._oauth_tasks:
            self._oauth_tasks[integration_id].cancel()

        task = asyncio.create_task(self._run_accounts_add(integration_id, request_id))
        self._oauth_tasks[integration_id] = task

    async def _run_accounts_add(
        self, integration_id: str, request_id: Optional[str]
    ) -> None:
        """Execute the add-account OAuth flow and broadcast the result."""
        try:
            from app.integrations import get_system

            system = get_system()
            if system.registry.get(integration_id) is None:
                raise LookupError(f"Unknown integration '{integration_id}'")
            ok, message, accounts = await system.add_account(integration_id)
            await self._broadcast(
                {
                    "type": "integration_accounts_add_result",
                    "data": {
                        "id": integration_id,
                        "requestId": request_id,
                        "ok": bool(ok),
                        "message": message,
                        "accounts": self._accounts_payload(
                            accounts or [], integration_id
                        ),
                    },
                }
            )
            if ok:
                await self._handle_integration_list()
        except asyncio.CancelledError:
            await self._broadcast(
                {
                    "type": "integration_accounts_add_result",
                    "data": self._with_accounts(
                        {
                            "id": integration_id,
                            "requestId": request_id,
                            "ok": False,
                            "message": tui("integration_add_account_cancelled"),
                        },
                        self._current_accounts(integration_id),
                    ),
                }
            )
        except Exception as e:
            # Contract note: the add-result failure text travels in "message"
            # (Settings/types.ts IntegrationAccountsAddResult has no "error"
            # field), unlike apply_account_changes_result which uses "error".
            await self._broadcast(
                {
                    "type": "integration_accounts_add_result",
                    "data": self._with_accounts(
                        {
                            "id": integration_id,
                            "requestId": request_id,
                            "ok": False,
                            "message": str(e),
                        },
                        self._current_accounts(integration_id),
                    ),
                }
            )
        finally:
            self._oauth_tasks.pop(integration_id, None)

    async def _handle_integration_apply_account_changes(
        self,
        integration_id: str,
        request_id: Optional[str] = None,
        changes: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Apply one batched set of account edits from the Manage modal.

        ``changes`` = {"disconnect": [identity...], "primary": identity|None,
        "aliases": {identity: alias|None}, "listen": {identity: bool}}.
        The integration system applies disconnects → primary → aliases → listen flags
        inside its storage lock. Sync file I/O, so it runs in a thread. On
        failure the frontend keeps its staged edits, so the error payload
        carries the *current* (unchanged) account list.
        """
        try:
            from craftos_integrations.contracts import AccountResolutionError
            from app.integrations import get_system

            system = get_system()
            if system.registry.get(integration_id) is None:
                raise LookupError(f"Unknown integration '{integration_id}'")
            try:
                accounts = await asyncio.to_thread(
                    system.apply_account_changes, integration_id, changes or {}
                )
                # Batched disconnects need the platform-specific teardown too
                # (whatsapp_web: stop the account's bridge, delete its
                # session dir) — core removal only edits the AccountSet.
                try:
                    from app.data.action.integrations._helpers import (
                        platform_teardown_accounts_async,
                    )

                    # Awaited (we're already off the WS handler in a task):
                    # the result broadcast below must reflect completed
                    # teardown, not a fire-and-forget race.
                    await platform_teardown_accounts_async(
                        integration_id, (changes or {}).get("disconnect") or []
                    )
                except Exception as e:
                    logger.warning(
                        f"[INTEGRATIONS] platform teardown after batched "
                        f"disconnect failed for {integration_id}: {e!r}"
                    )
                await self._broadcast(
                    {
                        "type": "integration_apply_account_changes_result",
                        "data": {
                            "id": integration_id,
                            "requestId": request_id,
                            "ok": True,
                            "accounts": self._accounts_payload(
                                accounts, integration_id
                            ),
                        },
                    }
                )
                await self._handle_integration_list()
            except (ValueError, AccountResolutionError) as e:
                await self._broadcast(
                    {
                        "type": "integration_apply_account_changes_result",
                        "data": self._with_accounts(
                            {
                                "id": integration_id,
                                "requestId": request_id,
                                "ok": False,
                                "error": str(e),
                            },
                            self._current_accounts(integration_id),
                        ),
                    }
                )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_apply_account_changes_result",
                    "data": self._with_accounts(
                        {
                            "id": integration_id,
                            "requestId": request_id,
                            "ok": False,
                            "error": str(e),
                        },
                        self._current_accounts(integration_id),
                    ),
                }
            )

    # ==========================
    # Generic per-integration config
    # ==========================
    # Schema-driven: each integration declares ``config_class`` +
    # ``config_fields`` on its handler. These two handlers work for
    # every integration with no per-id branching.

    async def _handle_figma_canvas_control(self, data: dict) -> None:
        """Settings can pair/stop a canvas; design writes remain agent actions."""
        from app.ui_layer.settings.figma_canvas import control_canvas

        result = await control_canvas(self._system_for("figma"), data)
        await self._broadcast({"type": "figma_canvas_result", "data": result})

    async def _handle_composio_apps(self, data: dict, ws=None) -> None:
        """The Composio page in Settings: list, connect and manage its apps.

        Answers go to the page that asked: sign-in links and polling state
        mean nothing to another tab."""
        from app.ui_layer.settings.composio_apps import control_apps

        result, note = await control_apps(self._system_for("composio"), data)
        if note:
            self._notify_agent_integration_event(note)
        await self._send_to(ws, {"type": "composio_apps_result", "data": result})

    async def _handle_integration_get_config(
        self, integration_id: str, request_id: Optional[str] = None
    ) -> None:
        """Send the integration's config schema + current values to the frontend."""
        try:
            from craftos_integrations import get_config, get_config_schema, get_metadata

            meta = get_metadata(integration_id)
            if meta is None:
                await self._broadcast(
                    {
                        "type": "integration_config",
                        "data": {
                            "id": integration_id,
                            "requestId": request_id,
                            "success": False,
                            "error": tui("integration_unknown_generic"),
                        },
                    }
                )
                return
            await self._broadcast(
                {
                    "type": "integration_config",
                    "data": {
                        "id": integration_id,
                        "requestId": request_id,
                        "success": True,
                        "schema": get_config_schema(integration_id) or [],
                        "values": get_config(integration_id) or {},
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_config",
                    "data": {
                        "id": integration_id,
                        "requestId": request_id,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_integration_update_config(
        self,
        integration_id: str,
        values: dict,
        expected_values: Optional[dict] = None,
        request_id: Optional[str] = None,
    ) -> None:
        """Persist new config values; return the post-write state so the UI can refresh."""
        try:
            from craftos_integrations import get_config, update_config

            ok, message = update_config(
                integration_id, values or {}, expected_values=expected_values
            )
            await self._broadcast(
                {
                    "type": "integration_config_updated",
                    "data": {
                        "id": integration_id,
                        "requestId": request_id,
                        "success": ok,
                        "message": message,
                        "values": get_config(integration_id) if ok else None,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "integration_config_updated",
                    "data": {
                        "id": integration_id,
                        "requestId": request_id,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    # =====================
    # Playbook Handlers
    # =====================

    async def _handle_playbook_list(self) -> None:
        """Read the bundled playbook catalogue and broadcast it to the client.

        Lookup order mirrors `get_default_picture_path` for read-only bundled
        assets: APP_DATA_PATH first (source mode + writable per-user dir),
        then `_MEIPASS/app/data/playbooks` so packaged builds resolve too.
        """
        candidates = [APP_DATA_PATH / "playbooks" / "catalogue.json"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(
                Path(meipass) / "app" / "data" / "playbooks" / "catalogue.json"
            )

        catalogue_path: Optional[Path] = next(
            (p for p in candidates if p.exists()), None
        )

        if catalogue_path is None:
            await self._broadcast(
                {
                    "type": "playbook_list",
                    "data": {
                        "success": False,
                        "error": tui("playbook_catalogue_not_found"),
                        "playbooks": [],
                    },
                }
            )
            return

        try:
            with open(catalogue_path, "r", encoding="utf-8") as f:
                catalogue = json.load(f)
            await self._broadcast(
                {
                    "type": "playbook_list",
                    "data": {
                        "success": True,
                        "playbooks": catalogue.get("playbooks", []),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[PLAYBOOK] Failed to read catalogue: {e}")
            await self._broadcast(
                {
                    "type": "playbook_list",
                    "data": {
                        "success": False,
                        "error": str(e),
                        "playbooks": [],
                    },
                }
            )

    async def _send_to(self, ws, message: Dict[str, Any]) -> None:
        """Send to one connection (session-scoped flows); falls back to a
        broadcast when the requesting socket is unknown/closed."""
        channel = self._channels.get(ws) if ws is not None else None
        if channel is not None and not channel.closed:
            channel.send_json(_with_request_id(message))
            return
        await self._broadcast(message)

    # ── Outbound channels for the chat browser panels (app/mini_browser/ws.py,
    # MiniBrowserAdapter): direct per-socket delivery, never a broadcast. ──

    def send_only_to(self, ws, message: Dict[str, Any]) -> bool:
        """Send to one connection only. Unlike ``_send_to`` there is no
        broadcast fallback: when that connection is gone the message is
        dropped, so replies meant for one tab (saved logins) never reach
        another. Returns whether it was queued."""
        channel = self.client_channel(ws)
        if channel is None:
            return False
        channel.send_json(_with_request_id(message))
        return True

    def client_channel(self, ws) -> Optional[ClientChannel]:
        """The open outbound channel of ``ws``, or None when it is gone."""
        channel = self._channels.get(ws) if ws is not None else None
        return None if channel is None or channel.closed else channel

    def client_channels(self) -> List[ClientChannel]:
        """The open outbound channel of every connected socket."""
        return [channel for channel in self._channels.values() if not channel.closed]

    async def _handle_qr_start(
        self, integration_id: str, ws=None, force: bool = False
    ) -> None:
        """Start a QR login and return the QR to the requesting connection
        only. ``force`` (explicit user click) lets the provider replace a
        login already in progress."""
        from app.integrations import qr_login_start

        try:
            result = await qr_login_start(integration_id, force=force)
        except Exception as e:
            result = {"success": False, "status": "error", "message": str(e)}
        await self._send_to(
            ws,
            {"type": "integration_qr_result", "data": {**result, "id": integration_id}},
        )

    async def _handle_qr_status(
        self, integration_id: str, session_id: str, ws=None
    ) -> None:
        """Poll a QR login (states: qr_ready / scanned / promoting /
        code_required / connected / timeout / cancelled / error). On
        connect the account is stored (an idempotent upsert, so a second
        poller gets the same connected result harmlessly)."""
        from app.integrations import qr_login_status

        try:
            result = await qr_login_status(integration_id, session_id)
        except Exception as e:
            logger.error(
                f"[INTEGRATIONS] {integration_id} QR session {session_id} "
                f"status failed: {e!r}"
            )
            result = {
                "success": False,
                "status": "error",
                "connected": False,
                "message": str(e),
            }
        await self._send_qr_status(integration_id, result, ws)

    async def _handle_qr_code(
        self, integration_id: str, session_id: str, code: str, ws=None
    ) -> None:
        """Pass the number the phone shows to a waiting QR login."""
        from app.integrations import qr_login_submit_code

        try:
            result = await qr_login_submit_code(integration_id, session_id, code)
        except Exception as e:
            result = {
                "success": False,
                "status": "error",
                "connected": False,
                "message": str(e),
            }
        await self._send_qr_status(integration_id, result, ws)

    async def _send_qr_status(
        self, integration_id: str, result: Dict[str, Any], ws=None
    ) -> None:
        # The credential never leaves the backend.
        data = {k: v for k, v in result.items() if k != "credential"}
        data["id"] = integration_id
        await self._send_to(ws, {"type": "integration_qr_status_result", "data": data})
        if result.get("connected"):
            # The integrations *list* refresh stays a broadcast — every tab
            # should see the new account.
            await self._handle_integration_list()

    async def _handle_qr_cancel(
        self, integration_id: str, session_id: str, ws=None
    ) -> None:
        """Cancel a QR login."""
        from app.integrations import qr_login_cancel

        try:
            result = await qr_login_cancel(integration_id, session_id)
        except Exception as e:
            result = {"success": False, "message": str(e)}
        await self._send_to(
            ws,
            {
                "type": "integration_qr_cancel_result",
                "data": {**result, "id": integration_id},
            },
        )

    async def _broadcast(self, message: Dict[str, Any]) -> None:
        """Queue a message for every connected client.

        Never waits on a slow client: each connection has its own outbound
        queue and writer task (ws_channel.py).
        """
        message = _with_request_id(message)
        # Mutation replies and status events also tell every view caching
        # that resource to refetch (resource_changes.py).
        for resource, ids in resource_changes_for_message(message):
            notify_resource_changed(resource, ids)
        self._phone.observe(message)
        self._acp.deliver(message)
        if not self._channels:
            return
        text = json.dumps(_for_windows(message))
        for channel in list(self._channels.values()):
            channel.send_text(text)

    async def _broadcast_error_to_chat(self, error_message: str) -> None:
        """Broadcast an error message to the chat panel for debugging."""
        import time

        try:
            await self._broadcast(
                {
                    "type": "chat_message",
                    "data": {
                        "sender": "System",
                        "content": f"[DEBUG ERROR] {error_message}",
                        "style": "error",
                        "timestamp": time.time(),
                        "messageId": f"error:{time.time()}",
                        "sessionId": "main",
                    },
                }
            )
        except Exception:
            # If broadcast fails, at least print to console
            print(f"[BROWSER ADAPTER] Failed to broadcast error: {error_message}")

    # ─────────────────────────────────────────────────────────────────────
    # File Operation Handlers
    # ─────────────────────────────────────────────────────────────────────

    def _validate_path(self, file_path: str) -> Path:
        """Validate that the path is within the workspace. Returns absolute path."""
        workspace = Path(AGENT_WORKSPACE_ROOT).resolve()
        # Normalize the path - handle both relative and absolute paths
        if file_path.startswith("/") or file_path.startswith("\\"):
            # Treat as relative to workspace
            target = workspace / file_path.lstrip("/\\")
        else:
            target = workspace / file_path
        target = target.resolve()

        # Security check - ensure path is within workspace. Containment by
        # path components, never by string prefix: "../workspace_x/f" resolves
        # to a SIBLING whose string starts with the workspace's.
        if not target.is_relative_to(workspace):
            raise ValueError(f"Path '{file_path}' is outside workspace")

        return target

    def _get_file_info(self, path: Path) -> Dict[str, Any]:
        """Get file/directory information."""
        workspace = Path(AGENT_WORKSPACE_ROOT).resolve()
        stat = path.stat()
        rel_path = str(path.relative_to(workspace)).replace("\\", "/")

        return {
            "name": path.name,
            "path": rel_path,
            "type": "directory" if path.is_dir() else "file",
            "size": stat.st_size if path.is_file() else None,
            "modified": int(stat.st_mtime * 1000),  # milliseconds for JS
        }

    async def _handle_file_list(
        self, directory: str, offset: int = 0, limit: int = 50, search: str = ""
    ) -> None:
        """List files in a directory within the workspace with pagination and search."""
        try:

            def _list_page():
                # Every step stats the disk: all of it runs off the loop.
                workspace = Path(AGENT_WORKSPACE_ROOT).resolve()

                # Ensure workspace exists
                if not workspace.exists():
                    workspace.mkdir(parents=True, exist_ok=True)

                if directory:
                    target = self._validate_path(directory)
                else:
                    target = workspace

                if not target.exists():
                    raise FileNotFoundError(f"Directory not found: {directory}")

                if not target.is_dir():
                    raise ValueError(f"Path is not a directory: {directory}")

                # Collect and sort all files (a stat per entry)
                all_files = sorted(
                    target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())
                )

                # Apply search filter
                if search:
                    search_lower = search.lower()
                    all_files = [f for f in all_files if search_lower in f.name.lower()]

                # Apply pagination
                paginated = all_files[offset : offset + limit]
                return len(all_files), [self._get_file_info(item) for item in paginated]

            total, files = await asyncio.to_thread(_list_page)

            await self._broadcast(
                {
                    "type": "file_list",
                    "data": {
                        "directory": directory,
                        "files": files,
                        "total": total,
                        "hasMore": offset + limit < total,
                        "offset": offset,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_list",
                    "data": {
                        "directory": directory,
                        "files": [],
                        "total": 0,
                        "hasMore": False,
                        "offset": 0,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_read(self, file_path: str) -> None:
        """Read file content."""
        try:

            def _read():
                # Up to 10 MB from disk: off the loop.
                target = self._validate_path(file_path)

                if not target.exists():
                    raise FileNotFoundError(f"File not found: {file_path}")

                if target.is_dir():
                    raise ValueError(f"Cannot read directory as file: {file_path}")

                # Check file size (limit to 10MB for text preview)
                if target.stat().st_size > 10 * 1024 * 1024:
                    raise ValueError("File too large to preview (max 10MB)")

                # Try to read as text, fallback to binary info
                try:
                    content = target.read_text(encoding="utf-8")
                    is_binary = False
                except UnicodeDecodeError:
                    content = None
                    is_binary = True

                return content, is_binary, self._get_file_info(target)

            content, is_binary, file_info = await asyncio.to_thread(_read)

            await self._broadcast(
                {
                    "type": "file_read",
                    "data": {
                        "path": file_path,
                        "content": content,
                        "isBinary": is_binary,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_read",
                    "data": {
                        "path": file_path,
                        "content": None,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_write(self, file_path: str, content: str) -> None:
        """Write content to a file."""
        try:
            target = self._validate_path(file_path)

            # Ensure parent directory exists
            target.parent.mkdir(parents=True, exist_ok=True)

            target.write_text(content, encoding="utf-8")
            from app.security.memory_guard import record_owner_write

            # The file editor shows and saves the whole file.
            record_owner_write(target, whole_file=True)

            file_info = self._get_file_info(target)

            await self._broadcast(
                {
                    "type": "file_write",
                    "data": {
                        "path": file_path,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_write",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_create(self, file_path: str, file_type: str) -> None:
        """Create a new file or directory."""
        try:
            target = self._validate_path(file_path)

            if target.exists():
                raise ValueError(f"Path already exists: {file_path}")

            if file_type == "directory":
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()

            file_info = self._get_file_info(target)

            await self._broadcast(
                {
                    "type": "file_create",
                    "data": {
                        "path": file_path,
                        "fileType": file_type,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_create",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_delete(self, file_path: str) -> None:
        """Delete a file or directory."""
        try:
            target = self._validate_path(file_path)

            if not target.exists():
                raise FileNotFoundError(f"Path not found: {file_path}")

            if target.is_dir():
                await asyncio.to_thread(shutil.rmtree, target)
            else:
                await asyncio.to_thread(target.unlink)

            await self._broadcast(
                {
                    "type": "file_delete",
                    "data": {
                        "path": file_path,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_delete",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_rename(self, old_path: str, new_name: str) -> None:
        """Rename a file or directory."""
        try:
            target = self._validate_path(old_path)

            if not target.exists():
                raise FileNotFoundError(f"Path not found: {old_path}")

            # New path is in the same directory with new name
            new_target = target.parent / new_name

            # Validate new path is still within workspace
            self._validate_path(
                str(new_target.relative_to(Path(AGENT_WORKSPACE_ROOT).resolve()))
            )

            if new_target.exists():
                raise ValueError(f"Target already exists: {new_name}")

            target.rename(new_target)

            file_info = self._get_file_info(new_target)

            await self._broadcast(
                {
                    "type": "file_rename",
                    "data": {
                        "oldPath": old_path,
                        "newPath": str(
                            new_target.relative_to(Path(AGENT_WORKSPACE_ROOT).resolve())
                        ).replace("\\", "/"),
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_rename",
                    "data": {
                        "oldPath": old_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_batch_delete(self, paths: List[str]) -> None:
        """Delete multiple files/directories."""
        results = []
        for file_path in paths:
            try:
                target = self._validate_path(file_path)

                if not target.exists():
                    results.append(
                        {"path": file_path, "success": False, "error": "Not found"}
                    )
                    continue

                if target.is_dir():
                    await asyncio.to_thread(shutil.rmtree, target)
                else:
                    await asyncio.to_thread(target.unlink)

                results.append({"path": file_path, "success": True})
            except Exception as e:
                results.append({"path": file_path, "success": False, "error": str(e)})

        await self._broadcast(
            {
                "type": "file_batch_delete",
                "data": {
                    "results": results,
                    "success": all(r["success"] for r in results),
                },
            }
        )

    async def _handle_file_move(self, src_path: str, dest_path: str) -> None:
        """Move a file or directory."""
        try:
            src = self._validate_path(src_path)
            dest = self._validate_path(dest_path)

            if not src.exists():
                raise FileNotFoundError(f"Source not found: {src_path}")

            # If dest is a directory, move into it
            if dest.exists() and dest.is_dir():
                dest = dest / src.name

            if dest.exists():
                raise ValueError(f"Destination already exists: {dest_path}")

            await asyncio.to_thread(shutil.move, str(src), str(dest))

            file_info = self._get_file_info(dest)

            await self._broadcast(
                {
                    "type": "file_move",
                    "data": {
                        "srcPath": src_path,
                        "destPath": str(
                            dest.relative_to(Path(AGENT_WORKSPACE_ROOT).resolve())
                        ).replace("\\", "/"),
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_move",
                    "data": {
                        "srcPath": src_path,
                        "destPath": dest_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_copy(self, src_path: str, dest_path: str) -> None:
        """Copy a file or directory."""
        try:
            src = self._validate_path(src_path)
            dest = self._validate_path(dest_path)

            if not src.exists():
                raise FileNotFoundError(f"Source not found: {src_path}")

            # If dest is a directory, copy into it
            if dest.exists() and dest.is_dir():
                dest = dest / src.name

            if dest.exists():
                raise ValueError(f"Destination already exists: {dest_path}")

            if src.is_dir():
                await asyncio.to_thread(shutil.copytree, str(src), str(dest))
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(shutil.copy2, str(src), str(dest))

            file_info = self._get_file_info(dest)

            await self._broadcast(
                {
                    "type": "file_copy",
                    "data": {
                        "srcPath": src_path,
                        "destPath": str(
                            dest.relative_to(Path(AGENT_WORKSPACE_ROOT).resolve())
                        ).replace("\\", "/"),
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_copy",
                    "data": {
                        "srcPath": src_path,
                        "destPath": dest_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    @staticmethod
    def _write_b64_file(path: Path, content_b64: str) -> int:
        """Decode base64 content and write it to ``path`` (creating parent
        dirs); returns the byte count. Blocking: call via asyncio.to_thread."""
        content = base64.b64decode(content_b64)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return len(content)

    async def _handle_file_upload(self, file_path: str, content_b64: str) -> None:
        """Upload a file (content is base64 encoded)."""
        try:
            target = self._validate_path(file_path)

            # Decode and write off the loop (uploads can be up to 100 MB)
            await asyncio.to_thread(self._write_b64_file, target, content_b64)

            file_info = self._get_file_info(target)

            await self._broadcast(
                {
                    "type": "file_upload",
                    "data": {
                        "path": file_path,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_upload",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_file_download(self, file_path: str) -> None:
        """Download a file (returns base64 encoded content)."""
        try:
            target = self._validate_path(file_path)

            if not target.exists():
                raise FileNotFoundError(f"File not found: {file_path}")

            if target.is_dir():
                raise ValueError(f"Cannot download directory: {file_path}")

            def _read_b64() -> str:
                return base64.b64encode(target.read_bytes()).decode("utf-8")

            # Read and encode as base64
            content_b64 = await asyncio.to_thread(_read_b64)

            file_info = self._get_file_info(target)

            await self._broadcast(
                {
                    "type": "file_download",
                    "data": {
                        "path": file_path,
                        "content": content_b64,
                        "fileInfo": file_info,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "file_download",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_chat_history(
        self,
        session_id: str,
        before_timestamp: Optional[float] = None,
        limit: int = 50,
        ws=None,
    ) -> None:
        """Load a session's chat messages (paged) for infinite scroll."""

        async def _reply(payload: Dict[str, Any]) -> None:
            message = {"type": "chat_history", "data": payload}
            if ws is not None:
                await self._send_to(ws, message)
            else:
                await self._broadcast(message)

        def _load_page() -> List[ChatMessage]:
            if before_timestamp is not None:
                return self._chat.get_messages_before(
                    before_timestamp, session_id=session_id, limit=limit
                )
            # Initial page: most recent messages for the session.
            storage = self._chat._storage
            stored = (
                storage.get_recent_messages(session_id=session_id, limit=limit)
                if storage
                else []
            )
            return [BrowserChatComponent._stored_to_chat_message(s) for s in stored]

        try:
            messages = await self._chat.run_storage(_load_page)

            await _reply(
                {
                    "sessionId": session_id,
                    "messages": [m.to_dict() for m in messages],
                    "hasMore": len(messages) == limit,
                }
            )
        except Exception as e:
            await _reply(
                {
                    "sessionId": session_id,
                    "messages": [],
                    "hasMore": False,
                    "error": str(e),
                }
            )

    async def _handle_chat_message_with_attachments(
        self,
        content: str,
        attachments: List[Dict[str, Any]],
        session_id: str = "main",
        client_id: Optional[str] = None,
        references: Optional[List[Dict[str, Any]]] = None,
        ws=None,
        app_view: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Deduplicate retries of one client submission before resolving
        sources, saving attachments or enqueueing."""
        if not client_id or not self._chat._storage:
            await self._submit_chat_context(
                content, attachments, session_id, client_id, references, ws, app_view
            )
            return
        from app.references.service import SubmissionGate, submission_message_id

        if not hasattr(self, "_reference_submission_gate"):
            self._reference_submission_gate = SubmissionGate()
        key = submission_message_id(session_id, client_id)
        async with self._reference_submission_gate.hold(key):
            try:
                previous = await self._chat.run_storage(
                    self._chat._storage.get_message_by_id, session_id, key
                )
            except Exception:
                if not references:
                    # Attachment-only messages stay best-effort, as before:
                    # an unreadable store must not block them.
                    previous = None
                else:
                    await self._send_to(
                        ws,
                        {
                            "type": "message_rejected",
                            "data": {
                                "sessionId": session_id,
                                "clientId": client_id,
                                "error": "Chat storage is unavailable. Please retry.",
                            },
                        },
                    )
                    return
            if previous:
                message = self._chat._stored_to_chat_message(previous)
                message.client_id = client_id
                await self._send_to(
                    ws, {"type": "chat_message", "data": message.to_dict()}
                )
                return
            await self._submit_chat_context(
                content, attachments, session_id, client_id, references, ws, app_view
            )

    async def _submit_chat_context(
        self,
        content: str,
        attachments: List[Dict[str, Any]],
        session_id: str = "main",
        client_id: Optional[str] = None,
        references: Optional[List[Dict[str, Any]]] = None,
        ws=None,
        app_view: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Normalize attachments/references and submit one enriched user message."""
        import uuid
        from app.ui_layer.state.ui_state import AgentStateType
        from app.ui_layer.events import UIEvent, UIEventType

        accepted = False
        try:
            from app.references import ReferenceService, create_reference_service

            snapshots: List[Dict[str, Any]] = []
            # Only a message that carries references depends on the reference
            # service (and its model-window budget); attachments never do.
            if references:
                service = create_reference_service(
                    sessions=self._controller.agent.session_manager,
                    storage=self._chat._storage,
                    llm=self._controller.agent.llm,
                )
                snapshots = await service.resolve(references, session_id)
            if snapshots and not content.strip():
                content = "Referenced: " + ", ".join(r["label"] for r in snapshots)
            processed_attachments: List[Attachment] = []
            attachment_note = ""

            if attachments:
                # Process each attachment - save to workspace/download/
                download_dir = Path(AGENT_WORKSPACE_ROOT) / "download"
                download_dir.mkdir(parents=True, exist_ok=True)

                parts = []
                for att in attachments:
                    name = att.get("name", "unknown")
                    file_type = att.get("type", "application/octet-stream")
                    size = att.get("size", 0)
                    content_b64 = att.get("content", "")

                    # Generate unique filename to avoid conflicts
                    unique_name = f"{uuid.uuid4().hex[:8]}_{name}"
                    file_path = download_dir / unique_name
                    relative_path = f"download/{unique_name}"
                    server_path = att.get("serverPath", "")

                    # Save file to workspace (base64 inline) or reference a
                    # file that was already uploaded via HTTP pre-upload.
                    if content_b64:
                        try:
                            size = await asyncio.to_thread(
                                self._write_b64_file, file_path, content_b64
                            )
                        except Exception as e:
                            print(
                                f"[BROWSER ADAPTER] Error saving attachment {name}: {e}"
                            )
                            continue
                    elif server_path:
                        # File was pre-uploaded via HTTP; it already lives in
                        # workspace/download/ — use its existing path directly.
                        pre_uploaded = Path(AGENT_WORKSPACE_ROOT) / server_path
                        if not pre_uploaded.exists():
                            print(
                                f"[BROWSER ADAPTER] Pre-uploaded file missing: {server_path}"
                            )
                            continue
                        relative_path = server_path
                        file_path = pre_uploaded
                        size = file_path.stat().st_size
                    else:
                        continue

                    # Create attachment object
                    attachment = Attachment(
                        name=name,
                        path=relative_path,
                        type=file_type,
                        size=size,
                        url=f"/api/workspace/{relative_path}",
                        **await asyncio.to_thread(
                            _picture_fields, relative_path, file_type
                        ),
                    )
                    processed_attachments.append(attachment)
                    parts.append(
                        f"{name} ({file_type}, {size} B), saved to workspace/{relative_path}"
                    )

                if parts:
                    attachment_note = "\n\nATTACHMENTS:\n" + "\n".join(parts)

            # Display user message in chat with clean content and visual attachments
            # (This is what the user sees in the chat bubble - no attachment metadata text)
            user_message = ChatMessage(
                sender="You",
                content=content,
                style="user",
                timestamp=time.time(),
                attachments=processed_attachments if processed_attachments else None,
                references=snapshots or None,
                session_id=session_id,
                client_id=client_id,
            )
            if client_id:
                # Deterministic per client submission, so a retry finds it.
                from app.references.service import submission_message_id

                user_message.message_id = submission_message_id(session_id, client_id)
            await self._chat.append_message(
                user_message, require_persistence=bool(snapshots)
            )
            accepted = True

            # Combine content with attachment info for agent context
            # (This is what the agent sees in the event stream - includes file paths)
            agent_context = (
                content + attachment_note + ReferenceService.render(snapshots)
            )

            if not agent_context.strip():
                return

            # It also closes the session's open questions, as in submit_message.
            agent_context = await self._close_open_questions(session_id, agent_context)

            # Update state and route to agent directly
            # (Skip submit_message to avoid duplicate chat message)
            self._controller._state_store.dispatch(
                "SET_AGENT_STATE", AgentStateType.WORKING.value
            )

            # Emit state change event so adapters can update status immediately
            self._controller._event_bus.emit(
                UIEvent(
                    type=UIEventType.AGENT_STATE_CHANGED,
                    data={
                        "state": AgentStateType.WORKING.value,
                        "status_message": "Agent is working...",
                    },
                    source_adapter=self._adapter_id,
                )
            )

            # Route directly to agent with full context
            payload = {
                "text": agent_context,
                "sender": {"id": self._adapter_id or "user", "type": "user"},
                "session_id": session_id,
            }

            payload["strict_session"] = bool(snapshots)
            if app_view:
                payload["app_view"] = app_view
            await self._controller._agent._handle_chat_message(payload)

        except Exception as e:
            import traceback

            from app.references import ReferenceError

            if accepted:
                # Saved and echoed already: resending the same submission is
                # deduplicated, so only a new message reaches the agent.
                error = (
                    "Your message was saved, but the agent could not start on "
                    "it. Send it again as a new message."
                )
            elif isinstance(e, ReferenceError):
                error = str(e)
            else:
                error = "The message could not be submitted. Please retry."
            if not accepted:
                await self._send_to(
                    ws,
                    {
                        "type": "message_rejected",
                        "data": {
                            "sessionId": session_id,
                            "clientId": client_id,
                            "error": error,
                        },
                    },
                )
            logger.warning(
                "[BROWSER ADAPTER] Reference/attachment submission failed: %s",
                type(e).__name__,
            )
            traceback.print_exc()
            if client_id and not accepted:
                return
            # A failure after acceptance needs a visible error, not a retry of
            # an already accepted message with potentially changed snapshots.
            error_message = ChatMessage(
                sender="System",
                content=error,
                style="error",
                timestamp=time.time(),
                session_id=session_id,
            )
            await self._chat.append_message(error_message)

    async def _handle_chat_attachment_upload(self, data: Dict[str, Any]) -> None:
        """Handle uploading a single attachment for chat."""
        import uuid

        try:
            name = data.get("name", "unknown")
            file_type = data.get("type", "application/octet-stream")
            content_b64 = data.get("content", "")

            if not content_b64:
                raise ValueError("No content provided")

            # Create download directory if needed
            download_dir = Path(AGENT_WORKSPACE_ROOT) / "download"
            download_dir.mkdir(parents=True, exist_ok=True)

            # Generate unique filename
            unique_name = f"{uuid.uuid4().hex[:8]}_{name}"
            file_path = download_dir / unique_name
            relative_path = f"download/{unique_name}"

            # Decode and save file (off the loop)
            size = await asyncio.to_thread(self._write_b64_file, file_path, content_b64)

            # Build response
            await self._broadcast(
                {
                    "type": "chat_attachment_upload",
                    "data": {
                        "success": True,
                        "attachment": {
                            "name": name,
                            "path": relative_path,
                            "type": file_type,
                            "size": size,
                            "url": f"/api/workspace/{relative_path}",
                        },
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "chat_attachment_upload",
                    "data": {
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_open_file(self, file_path: str) -> None:
        """Open a file with the system default application."""
        import subprocess
        import platform

        try:
            target = self._validate_path(file_path)

            if not target.exists():
                raise FileNotFoundError(f"File not found: {file_path}")

            # Open file with default application based on OS
            system = platform.system()
            if system == "Windows":
                await asyncio.to_thread(os.startfile, str(target))
            elif system == "Darwin":  # macOS
                await asyncio.to_thread(
                    subprocess.run, ["open", str(target)], check=True
                )
            else:  # Linux and others
                await asyncio.to_thread(
                    subprocess.run, ["xdg-open", str(target)], check=True
                )

            await self._broadcast(
                {
                    "type": "open_file",
                    "data": {
                        "path": file_path,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "open_file",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    async def _handle_open_folder(self, file_path: str) -> None:
        """Open the folder containing a file in the system file explorer."""
        import subprocess
        import platform

        try:
            target = self._validate_path(file_path)

            if not target.exists():
                raise FileNotFoundError(f"File not found: {file_path}")

            # Get parent folder
            folder = target.parent if target.is_file() else target

            # Open folder with file explorer based on OS
            system = platform.system()
            if system == "Windows":
                # Use explorer with /select to highlight the file
                if target.is_file():
                    cmd = ["explorer", "/select,", str(target)]
                else:
                    cmd = ["explorer", str(folder)]
            elif system == "Darwin":  # macOS
                if target.is_file():
                    cmd = ["open", "-R", str(target)]
                else:
                    cmd = ["open", str(folder)]
            else:  # Linux and others
                cmd = ["xdg-open", str(folder)]
            await asyncio.to_thread(subprocess.run, cmd, check=True)

            await self._broadcast(
                {
                    "type": "open_folder",
                    "data": {
                        "path": file_path,
                        "success": True,
                    },
                }
            )
        except Exception as e:
            await self._broadcast(
                {
                    "type": "open_folder",
                    "data": {
                        "path": file_path,
                        "success": False,
                        "error": str(e),
                    },
                }
            )

    def _prepare_attachment(self, file_path: str) -> Attachment:
        """
        Prepare a file for attachment by validating and copying if needed.

        Args:
            file_path: Absolute path or path relative to workspace

        Returns:
            Attachment object ready to be sent

        Raises:
            FileNotFoundError: If file doesn't exist
            ValueError: If path points to a directory
        """
        import uuid
        import shutil
        import mimetypes

        # Handle both absolute and relative paths
        source_path = Path(file_path)

        # Check if it's an absolute path
        if source_path.is_absolute():
            target = source_path
        else:
            # Treat as relative to workspace
            target = self._validate_path(file_path)

        if not target.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        if target.is_dir():
            raise ValueError(f"Cannot attach directory: {file_path}")

        file_name = target.name
        file_size = target.stat().st_size

        # If file is outside workspace, copy it to workspace/download/
        workspace = Path(AGENT_WORKSPACE_ROOT).resolve()
        if not str(target.resolve()).startswith(str(workspace)):
            # Copy file to workspace download folder
            download_dir = workspace / "download"
            download_dir.mkdir(parents=True, exist_ok=True)

            # Generate unique filename to avoid conflicts
            unique_name = f"{uuid.uuid4().hex[:8]}_{file_name}"
            dest_path = download_dir / unique_name
            shutil.copy2(target, dest_path)

            # Update paths for the attachment
            relative_path = f"download/{unique_name}"
            source = str(target)
        else:
            source = ""
            # File is already in workspace, get relative path
            relative_path = str(target.relative_to(workspace)).replace("\\", "/")

        # Determine MIME type
        mime_type, _ = mimetypes.guess_type(file_name)
        if mime_type is None:
            mime_type = "application/octet-stream"

        return Attachment(
            name=file_name,
            path=relative_path,
            type=mime_type,
            size=file_size,
            url=f"/api/workspace/{relative_path}",
            source=source,
            **_picture_fields(relative_path, mime_type),
        )

    async def _initial_state_reads(self) -> Dict[str, Any]:
        """The blocking part of the connect snapshot: the last-seen message
        ids, a chat-storage query run on the ordered chat worker so it sees
        every earlier insert."""
        storage = self._chat._storage
        if storage is None:
            return {}
        return await self._chat.run_storage(storage.get_last_seen_message_ids)

    def _get_initial_state(
        self, last_seen_message_ids: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get initial state for new connections, from the blocking read
        _initial_state_reads made."""
        from app.onboarding import onboarding_manager

        state = self._controller.state

        from app.config import get_app_version
        from app.updater import update_state

        return {
            "version": get_app_version(),
            "agentState": state.agent_state.value,
            "guiMode": state.gui_mode,
            "needsHardOnboarding": onboarding_manager.needs_hard_onboarding,
            "agentName": onboarding_manager.state.agent_name or "Agent",
            "mascotColors": onboarding_manager.state.mascot_colors,
            "desktopMascot": self._desktop_mascot.state(),
            "sessions": [
                self._session_info(s)
                for s in self._controller.agent.session_manager.list_sessions()
            ],
            # Sessions with a run currently in flight — seeds the per-session
            # typing indicator on connect/reload.
            "busySessions": sorted(self._controller.agent.busy_sessions),
            "updateState": update_state(),
            # Runs waiting for their background tasks: session id -> task ids.
            "waitingSessions": {
                sid: self._controller.agent._waiting_on(sid)
                for sid in self._controller.agent.waiting_runs
            },
            # Recent messages only (D17 cap per session); each Chat view pages
            # older history through chat_history. ChatMessage.to_dict() always
            # carries sessionId.
            "messages": [m.to_dict() for m in self._chat.get_recent_messages()],
            "lastSeenMessageIds": last_seen_message_ids,
            # Recent activity items (per-session inline feed); each carries sessionId.
            "actions": [
                _row_for_windows(BrowserActionPanelComponent._item_payload(a))
                for a in self._action_panel.get_recent_items()
            ],
            "status": self._status_bar.get_status(),
        }

    async def _spa_handler(self, request: "web.Request") -> "web.Response":
        """Serve index.html for SPA routing."""
        from aiohttp import web

        # Skip API and WebSocket routes
        path = request.path
        if path.startswith("/api/") or path.startswith("/ws"):
            raise web.HTTPNotFound()

        # Serve the built index.html
        index_path = FRONTEND_DIST / "index.html"

        if index_path.exists():
            return _index_response(index_path, self._port)
        else:
            # Fallback to inline HTML
            return web.Response(text=self._get_index_html(), content_type="text/html")

    async def _terminal_edition_page(self, request: "web.Request") -> "web.Response":
        """What a browser sees at the terminal edition's address."""
        from aiohttp import web

        return web.Response(
            text=(
                "CraftBot is running as the terminal edition.\n"
                "Open it in a terminal with: python craftbot.py tui\n"
            ),
            content_type="text/plain",
        )

    async def _index_handler(self, request: "web.Request") -> "web.Response":
        """Serve the main HTML page (fallback when no build exists)."""
        from aiohttp import web

        html = self._get_index_html()
        return web.Response(text=html, content_type="text/html")

    def _api_guard(self):
        """Middleware: /api/* refuses rebinding Hosts and foreign-origin writes
        (ws_auth.check_api_request). /ws guards its own handshake."""
        from aiohttp import web

        @web.middleware
        async def api_guard(request, handler):
            if request.path == "/api" or request.path.startswith("/api/"):
                rejected = self._ws_auth.check_api_request(
                    request.method, request.headers
                )
                if rejected:
                    logger.warning(
                        f"[BROWSER ADAPTER] Refused {request.method} {request.path} "
                        f"({rejected}): origin={request.headers.get('Origin')!r} "
                        f"host={request.headers.get('Host')!r}"
                    )
                    raise web.HTTPForbidden(reason="Request not allowed")
            return await handler(request)

        return api_guard

    async def _session_token_handler(self, request: "web.Request") -> "web.Response":
        """Hand the /ws session token to CraftBot's own UI.

        No CORS headers are ever set here, so a cross-origin page can't read
        the response; ws_auth also refuses rebinding Hosts and cross-site
        fetches outright.
        """
        from aiohttp import web

        rejected = self._ws_auth.check_token_request(request.headers)
        if rejected:
            logger.warning(
                f"[BROWSER ADAPTER] Refused session token ({rejected}): "
                f"origin={request.headers.get('Origin')!r} "
                f"host={request.headers.get('Host')!r}"
            )
            raise web.HTTPForbidden()
        return web.json_response(
            {"token": self._ws_auth.token},
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _state_handler(self, request: "web.Request") -> "web.Response":
        """API endpoint for current state."""
        from aiohttp import web

        return web.json_response(
            self._get_initial_state(await self._initial_state_reads())
        )

    async def _debug_loop_handler(self, request: "web.Request") -> "web.Response":
        """Event-loop stall statistics (app/ui_layer/diagnostics/loop_monitor.py)."""
        from aiohttp import web

        return web.json_response(self._loop_monitor.snapshot())

    async def _debug_flood_handler(self, request: "web.Request") -> "web.Response":
        """Dev-only: broadcast a synthetic burst of activity frames to every browser.

        Reproduces browser-side render load without the agent or an LLM. The
        frames are never persisted; a page reload clears them. Registered only
        with CRAFTBOT_DEBUG_ENDPOINTS=1.

        Query: sessionId (default "main"), count (1-5000, default 300),
        seconds (0-120, default 10).
        """
        from aiohttp import web

        try:
            count = max(1, min(int(request.query.get("count", 300)), 5000))
            seconds = max(0.0, min(float(request.query.get("seconds", 10)), 120.0))
        except ValueError:
            return web.json_response(
                {"error": "count and seconds must be numbers"}, status=400
            )
        session_id = request.query.get("sessionId", "main")
        asyncio.create_task(self._run_debug_flood(session_id, count, seconds))
        return web.json_response(
            {
                "started": True,
                "sessionId": session_id,
                "count": count,
                "seconds": seconds,
            }
        )

    async def _debug_block_handler(self, request: "web.Request") -> "web.Response":
        """Dev-only: block the event loop for ``seconds`` (0-30, default 5).

        Exercises the busy banner and the loop-stall detector. Registered only
        with CRAFTBOT_DEBUG_ENDPOINTS=1.
        """
        from aiohttp import web

        try:
            seconds = max(0.0, min(float(request.query.get("seconds", 5)), 30.0))
        except ValueError:
            return web.json_response({"error": "seconds must be a number"}, status=400)
        # Scheduled after the response is sent, so the caller gets its reply.
        asyncio.get_running_loop().call_later(0.2, time.sleep, seconds)
        return web.json_response({"blocking": True, "seconds": seconds})

    async def _run_debug_flood(
        self, session_id: str, count: int, seconds: float
    ) -> None:
        run_id = uuid.uuid4().hex[:8]
        interval = seconds / count
        for index in range(count):
            now_ms = int(time.time() * 1000)
            item_id = f"debug-flood-{run_id}-{index}"
            await self._broadcast(
                {
                    "type": "action_add",
                    "data": {
                        "id": item_id,
                        "name": "debug_flood",
                        "status": "running",
                        "itemType": "action",
                        "sessionId": session_id,
                        "createdAt": now_ms,
                        "completedAt": None,
                        "duration": None,
                        "input": None,
                        "output": None,
                        "error": None,
                    },
                }
            )
            await self._broadcast(
                {
                    "type": "action_update",
                    "data": {
                        "id": item_id,
                        "status": "completed",
                        "sessionId": session_id,
                        "completedAt": now_ms,
                        "duration": 0.0,
                        "output": None,
                        "error": None,
                    },
                }
            )
            if interval:
                await asyncio.sleep(interval)

    async def _theme_css_handler(self, request: "web.Request") -> "web.Response":
        """Serve theme CSS variables."""
        from aiohttp import web

        css = self._theme_adapter.get_theme_css()
        return web.Response(text=css, content_type="text/css")

    async def _workspace_file_handler(self, request: "web.Request") -> "web.Response":
        """Serve files from the workspace directory.

        Pass ?download=1 to force Content-Disposition: attachment (triggers a
        browser Save-As dialog).  Omitting the param keeps 'inline' so chat
        attachment previews continue to work as before.

        Uses web.FileResponse for true streaming — no full-file read into RAM —
        which supports arbitrarily large files and HTTP Range requests.
        """
        from aiohttp import web

        try:
            file_path = request.match_info.get("path", "")

            if not file_path:
                raise web.HTTPNotFound()

            target = self._validate_path(file_path)

            if not target.exists():
                raise web.HTTPNotFound()

            if target.is_dir():
                raise web.HTTPBadRequest(reason="Cannot serve directory")

            disposition = (
                "attachment" if request.rel_url.query.get("download") else "inline"
            )

            return web.FileResponse(
                target,
                headers={
                    "Content-Disposition": f'{disposition}; filename="{target.name}"',
                    "Cache-Control": "no-cache",
                },
            )
        except ValueError as e:
            raise web.HTTPForbidden(reason=str(e))
        except FileNotFoundError:
            raise web.HTTPNotFound()
        except Exception as e:
            raise web.HTTPInternalServerError(reason=str(e))

    async def _generative_ui_map_handler(
        self, request: "web.Request"
    ) -> "web.Response":
        """What a Generative UI output's map shows beside its tiles."""
        from aiohttp import web

        from app.config import get_generative_ui_settings

        settings = get_generative_ui_settings()
        return web.json_response(
            {
                "attribution": settings["map_attribution"],
                "maxZoom": settings["map_max_zoom"],
            }
        )

    async def _generative_ui_tile_handler(
        self, request: "web.Request"
    ) -> "web.Response":
        """A map tile for a Generative UI output, fetched by CraftBot
        (app.map_tiles): the sandboxed page cannot identify itself to the
        tile server."""
        from aiohttp import web

        from app import map_tiles
        from app.config import get_generative_ui_settings

        z, x, y = (int(request.match_info[key]) for key in ("z", "x", "y"))
        if not map_tiles.valid_tile(
            z, x, y, get_generative_ui_settings()["map_max_zoom"]
        ):
            raise web.HTTPNotFound()
        try:
            data, content_type = await map_tiles.get_tile(z, x, y)
        except map_tiles.TileUnavailable as exc:
            logger.warning(f"[GENERATIVE_UI] Map tile {z}/{x}/{y} unavailable: {exc}")
            raise web.HTTPBadGateway()
        return web.Response(
            body=data,
            content_type=content_type,
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _generative_ui_image_handler(
        self, request: "web.Request"
    ) -> "web.Response":
        """Serve a Generative UI output's image (ChatStorage.store_ui_images).
        The output panel reads it and hands it to the sandbox; the file name
        is its content hash, so it never changes."""
        from aiohttp import web

        from app.usage.chat_storage import get_chat_storage

        path = request.match_info.get("path", "")
        file = get_chat_storage().ui_image_file(path)
        if file is None:
            raise web.HTTPNotFound()
        return web.FileResponse(
            file,
            headers={
                "Content-Type": _UI_IMAGE_TYPES[file.suffix],
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def _get_index_html(self) -> str:
        """Get the index HTML for the browser interface."""
        return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CraftBot</title>
    <link rel="stylesheet" href="/api/theme.css">
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: var(--color-black);
            color: var(--color-white);
            height: 100vh;
            display: flex;
            flex-direction: column;
        }
        .header {
            padding: 1rem;
            border-bottom: 1px solid var(--color-dark-gray);
        }
        .header h1 {
            color: var(--color-primary);
            font-size: 1.5rem;
        }
        .main {
            flex: 1;
            display: flex;
            overflow: hidden;
        }
        .chat-panel {
            flex: 2;
            display: flex;
            flex-direction: column;
            border-right: 1px solid var(--color-dark-gray);
        }
        .chat-messages {
            flex: 1;
            overflow-y: auto;
            padding: 1rem;
        }
        .message {
            margin-bottom: 0.5rem;
            padding: 0.5rem;
            border-radius: 4px;
        }
        .message.user { background: rgba(255,255,255,0.1); }
        .message.agent { background: rgba(255,79,24,0.1); }
        .message.system { background: rgba(160,160,160,0.1); }
        .message.error { background: rgba(255,51,51,0.1); }
        .message-label {
            font-weight: bold;
            margin-right: 0.5rem;
        }
        .message-label.user { color: var(--color-white); }
        .message-label.agent { color: var(--color-primary); }
        .message-label.system { color: var(--color-gray); }
        .message-label.error { color: var(--color-red); }
        .input-area {
            padding: 1rem;
            border-top: 1px solid var(--color-dark-gray);
        }
        .input-area input {
            width: 100%;
            padding: 0.75rem;
            border: 1px solid var(--color-dark-gray);
            border-radius: 4px;
            background: var(--color-black);
            color: var(--color-white);
            font-size: 1rem;
        }
        .input-area input:focus {
            outline: none;
            border-color: var(--color-primary);
        }
        .action-panel {
            flex: 1;
            padding: 1rem;
            overflow-y: auto;
        }
        .action-panel h2 {
            color: var(--color-primary);
            font-size: 1rem;
            margin-bottom: 1rem;
        }
        .action-item {
            padding: 0.5rem;
            margin-bottom: 0.25rem;
            border-radius: 4px;
            background: rgba(255,255,255,0.05);
        }
        .action-item.task { font-weight: bold; }
        .action-item .icon {
            margin-right: 0.5rem;
        }
        .action-item.running .icon { color: var(--color-primary); }
        .action-item.completed .icon { color: var(--color-green); }
        .action-item.error .icon { color: var(--color-red); }
        .status-bar {
            padding: 0.5rem 1rem;
            background: rgba(255,255,255,0.05);
            border-top: 1px solid var(--color-dark-gray);
            font-size: 0.875rem;
            color: var(--color-gray);
        }
        .connecting {
            position: fixed;
            top: 50%;
            left: 50%;
            transform: translate(-50%, -50%);
            text-align: center;
        }
        .connecting h2 { color: var(--color-primary); }
    </style>
</head>
<body>
    <div id="app">
        <div class="connecting">
            <h2>CraftBot</h2>
            <p>Connecting...</p>
        </div>
    </div>
    <script>
        const app = document.getElementById('app');
        let ws;
        let state = { messages: [], actions: [], status: 'Connecting...' };

        async function connect() {
            const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
            let token;
            try {
                const resp = await fetch('/api/session-token', { cache: 'no-store' });
                token = (await resp.json()).token;
            } catch (err) {
                setTimeout(connect, 2000);
                return;
            }
            ws = new WebSocket(`${protocol}//${location.host}/ws`, ['craftbot', `craftbot-auth.${token}`]);

            ws.onopen = () => {
                console.log('Connected to CraftBot');
            };

            ws.onmessage = (event) => {
                const msg = JSON.parse(event.data);
                handleMessage(msg);
            };

            ws.onclose = () => {
                console.log('Disconnected, reconnecting...');
                setTimeout(connect, 2000);
            };

            ws.onerror = (err) => {
                console.error('WebSocket error:', err);
            };
        }

        function handleMessage(msg) {
            switch (msg.type) {
                case 'init':
                    state = msg.data;
                    render();
                    break;
                case 'chat_message':
                    state.messages.push(msg.data);
                    renderMessages();
                    break;
                case 'chat_clear':
                    state.messages = [];
                    renderMessages();
                    break;
                case 'action_add':
                    state.actions.push(msg.data);
                    renderActions();
                    break;
                case 'action_update':
                    const action = state.actions.find(a => a.id === msg.data.id);
                    if (action) action.status = msg.data.status;
                    renderActions();
                    break;
                case 'action_clear':
                    state.actions = [];
                    renderActions();
                    break;
                case 'status_update':
                    state.status = msg.data.message;
                    renderStatus();
                    break;
            }
        }

        function render() {
            app.innerHTML = `
                <div class="header">
                    <h1>CraftBot</h1>
                </div>
                <div class="main">
                    <div class="chat-panel">
                        <div class="chat-messages" id="messages"></div>
                        <div class="input-area">
                            <input type="text" id="input" placeholder="Type a message..." />
                        </div>
                    </div>
                    <div class="action-panel">
                        <h2>Actions</h2>
                        <div id="actions"></div>
                    </div>
                </div>
                <div class="status-bar" id="status"></div>
            `;

            document.getElementById('input').addEventListener('keypress', (e) => {
                if (e.key === 'Enter' && e.target.value.trim()) {
                    ws.send(JSON.stringify({ type: 'message', content: e.target.value }));
                    e.target.value = '';
                }
            });

            renderMessages();
            renderActions();
            renderStatus();
        }

        function renderMessages() {
            const container = document.getElementById('messages');
            if (!container) return;

            container.innerHTML = state.messages.map(m => `
                <div class="message ${m.style}">
                    <span class="message-label ${m.style}">${m.sender}:</span>
                    ${m.content}
                </div>
            `).join('');

            container.scrollTop = container.scrollHeight;
        }

        function renderActions() {
            const container = document.getElementById('actions');
            if (!container) return;

            const icons = { running: '*', completed: '+', error: 'x' };
            container.innerHTML = state.actions.map(a => `
                <div class="action-item ${a.itemType} ${a.status}">
                    <span class="icon">[${icons[a.status] || 'o'}]</span>
                    ${a.name}
                </div>
            `).join('');
        }

        function renderStatus() {
            const container = document.getElementById('status');
            if (container) container.textContent = state.status;
        }

        connect();
    </script>
</body>
</html>"""
