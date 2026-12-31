# -*- coding: utf-8 -*-
"""Apps outside CraftBot that are connected through the ACP bridge.

``craftbot acp`` (app/ui_layer/acp, Node) speaks the Agent Client Protocol
with an app such as an editor and connects here, on the same /ws endpoint as
CraftBot's windows (``/ws?client=acp``). It is not a window:

- it gets the frames of the chats it opened and nothing else, so no other
  chat of the user ever reaches the app;
- it can only do what an app needs (``_HANDLERS``); settings, files and the
  other chats are out of its reach;
- it does not count as an open CraftBot window: it starts no first-run
  questions, and an approval waits for it only when it shows that chat.

A chat it opens is a normal CraftBot chat with a project folder. The windows
show it as well, and work goes on there when the app closes.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Dict,
    List,
    Optional,
    Set,
)

from agent_core.core.action.project_folder import in_folder
from agent_core.core.action_framework.registry import action_kind, registry_instance
from agent_core.core.models.reasoning import ReasoningChoice
from agent_core.core.session import SessionType
from agent_core.utils.logger import logger
from app.session.message_outcomes import Outcome, Settled, current_message_id
from app.session.project_folder import (
    ProjectFolderError,
    checked_project,
    project_of,
    same_folder,
)
from app.session.tool_servers import tool_servers
from app.ui_layer.commands.executor import CommandExecutor

if TYPE_CHECKING:
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter
    from app.ui_layer.adapters.ws_channel import ClientChannel

# The value of the handshake's ``client`` parameter.
CLIENT = "acp"

# Version of the frames below. The bridge and CraftBot come from one install,
# but a CraftBot that was not restarted after an update is older than its
# bridge: the bridge then asks the user to restart it.
PROTOCOL = 1

# Frames about a chat that an app gets for the chats it opened.
_FRAMES = frozenset(
    {
        "action_add",
        "action_update",
        "agent_stream",
        "chat_message",
        "question_answered",
        "security_approval_request",
        "session_busy",
        "session_cleared",
        "session_deleted",
        "session_updated",
    }
)

# Slash commands an app may send besides the skills. The others change
# CraftBot itself (keys, settings, updates).
_COMMANDS = ("/clear", "/fold", "/tokens", "/help")

# An id the bridge makes for a new chat.
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")

# A file larger than this is shown without its old text.
_OLD_TEXT_LIMIT = 512 * 1024

# How much of a chat is sent when an app opens it.
_HISTORY_MESSAGES = 2000
_HISTORY_ACTIONS = 4000


@dataclass
class _Client:
    channel: "ClientChannel"
    owner: str
    sessions: Set[str] = field(default_factory=set)


class AcpRequestError(Exception):
    """A request that cannot be done. ``code`` is for the bridge, the text
    for the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AcpClients:
    def __init__(self, adapter: "BrowserAdapter") -> None:
        self._adapter = adapter
        self._clients: Dict[Any, _Client] = {}
        # Approval requests by id: their end names no session.
        self._approvals: Dict[str, str] = {}
        # Old text of the files being written, by run id.
        self._old_texts: Dict[str, Optional[str]] = {}
        # Ids of messages on their way to the agent.
        self._submitting: Set[str] = set()
        self._counter = 0
        # CraftBot is stopping: an app that connects again waits for the next.
        self.closed = False

    # ── connections ──

    def attach(self, ws: Any, channel: "ClientChannel") -> None:
        self._counter += 1
        self._clients[ws] = _Client(channel, f"acp-{self._counter}")
        channel.send_json({"type": "acp_ready", "data": self._state()})

    async def detach(self, ws: Any) -> None:
        client = self._clients.pop(ws, None)
        if client is None:
            return
        await client.channel.close()
        await tool_servers.release(client.owner)

    def channel_of(self, ws: Any) -> Optional["ClientChannel"]:
        client = self._clients.get(ws)
        return client.channel if client else None

    def shows(self, session_id: str) -> bool:
        """Whether an app that is connected now shows this chat."""
        return any(session_id in c.sessions for c in self._clients.values())

    async def close(self) -> None:
        self.closed = True
        await self.disconnect()

    async def disconnect(self) -> None:
        """End every connection. The work the apps asked for goes on."""

        async def end(ws: Any) -> None:
            await self.detach(ws)
            await ws.close()

        await asyncio.gather(*map(end, list(self._clients)), return_exceptions=True)

    @staticmethod
    def allowed() -> bool:
        """Whether apps may connect (Settings > Security)."""
        from app.security.policy import get_policy

        return get_policy().allow_other_apps

    def policy_changed(self) -> None:
        """The user changed a security setting (any thread)."""
        if not self.allowed():
            self._adapter.on_loop(lambda: self._adapter.run_task(self.disconnect()))

    @staticmethod
    def _state() -> Dict[str, Any]:
        from app.config import get_app_version
        from app.onboarding import onboarding_manager

        return {
            "protocol": PROTOCOL,
            "version": get_app_version(),
            "setupNeeded": bool(onboarding_manager.needs_hard_onboarding),
        }

    # ── frames to the apps ──

    def deliver(self, message: Dict[str, Any]) -> None:
        """A frame on its way to CraftBot's windows: the apps that opened its
        chat get it too."""
        kind = message.get("type")
        data = message.get("data") or {}
        if kind == "action_update":
            self._old_texts.pop(str(data.get("id")), None)
        if kind == "security_approval_resolved":
            session_id = self._approvals.pop(str(data.get("id")), None)
        elif kind in _FRAMES:
            session_id = (
                data.get("sessionId")
                or data.get("session_id")
                or (data.get("session") or {}).get("id")
            )
        else:
            return
        if not session_id or not self.shows(session_id):
            return
        if kind == "security_approval_request":
            self._approvals[str(data.get("id"))] = session_id
        elif kind == "action_add":
            message = {**message, "data": self._with_details(data)}
        elif kind == "agent_stream" and data.get("actions"):
            actions = [{**a, "kind": action_kind(a["name"])} for a in data["actions"]]
            message = {**message, "data": {**data, "actions": actions}}
        elif kind == "chat_message":
            message = {**message, "data": self._with_files(data)}
        self._send(session_id, message)

    def _send(self, session_id: str, message: Dict[str, Any]) -> None:
        text = None
        for client in list(self._clients.values()):
            if session_id in client.sessions:
                text = text or json.dumps(message)
                client.channel.send_text(text)

    def _with_details(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """An action row with what an app shows it with: its kind, the files
        it names and, for a written file, its old text."""
        if item.get("itemType") != "action":
            return item
        details: Dict[str, Any] = {"kind": action_kind(item["name"])}
        meta = registry_instance.metadata_of(item["name"])
        if meta is not None:
            details["action"] = meta.name
            details["paths"] = self._paths(item, meta)
        if item["id"] in self._old_texts:
            details["oldText"] = self._old_texts[item["id"]]
            details["oldTextKnown"] = True
        return {**item, **details}

    @staticmethod
    def _paths(item: Dict[str, Any], meta: Any) -> List[str]:
        """The files and folders of an action's input, as full paths."""
        try:
            inputs = json.loads(item.get("input") or "{}")
        except (TypeError, ValueError):
            return []
        project = project_of(item.get("sessionId"))
        found: List[str] = []
        for param in (*(meta.file_params or ()), *(meta.path_params or ())):
            value = inputs.get(param) if isinstance(inputs, dict) else None
            for path in value if isinstance(value, list) else [value]:
                if not isinstance(path, str) or not path.strip():
                    continue
                full = in_folder(path, project.folder) if project else path
                if Path(full).is_absolute() and full not in found:
                    found.append(full)
        return found

    @staticmethod
    def _with_files(message: Dict[str, Any]) -> Dict[str, Any]:
        """A chat message whose attachments name their file on this computer
        (the windows load them by their address)."""
        attachments = message.get("attachments")
        if not attachments:
            return message
        from app.config import AGENT_WORKSPACE_ROOT

        def file(a: Dict[str, Any]) -> str:
            # A file of the project itself, not the copy the windows show.
            return a.get("source") or str(Path(AGENT_WORKSPACE_ROOT) / a["path"])

        return {**message, "attachments": [{**a, "file": file(a)} for a in attachments]}

    # ── what the agent does, for the apps ──

    async def before_action(
        self,
        run_id: str,
        action: Any,
        inputs: Dict[str, Any],
        session_id: Optional[str],
    ) -> None:
        """An action is about to run (ActionManager observer): keep the text
        of a file it overwrites, so the app can show what changed."""
        if not session_id or not self.shows(session_id):
            return
        if getattr(action, "name", "") != "write_file":
            return
        path = inputs.get("file_path")
        if not isinstance(path, str) or not path:
            return

        def read() -> Optional[str]:
            file = Path(path)
            if not file.exists():
                return None  # a new file
            if not file.is_file() or file.stat().st_size > _OLD_TEXT_LIMIT:
                raise ValueError("not shown")
            return file.read_text(encoding=inputs.get("encoding") or "utf-8")

        try:
            self._old_texts[run_id] = await asyncio.to_thread(read)
        except (OSError, ValueError, LookupError):
            pass

    def todos_changed(self, session: Any, todos: List[Dict[str, Any]]) -> None:
        """The agent changed a chat's to-do list (any thread)."""
        if not self.shows(session.id):
            return
        message = {
            "type": "session_todos",
            "data": {"sessionId": session.id, "todos": todos},
        }
        self._adapter.on_loop(self._send, session.id, message)

    async def report_outcome(self, settled: Settled) -> None:
        """A message ended. Everything the run said and did goes first."""
        await self._adapter.controller.flush_session(settled.session_id)
        self._send(
            settled.session_id,
            {
                "type": "message_settled",
                "data": {
                    "sessionId": settled.session_id,
                    "clientId": settled.message_id,
                    "outcome": settled.outcome.value,
                    "error": settled.error,
                },
            },
        )

    # ── requests from the apps ──

    async def handle(self, ws: Any, data: Dict[str, Any]) -> None:
        client = self._clients.get(ws)
        if client is None:
            return
        kind = str(data.get("type"))
        handler = _HANDLERS.get(kind)
        try:
            if handler is None:
                raise AcpRequestError("unknown_request", f"Unknown request: {kind}")
            result = await handler(self, client, data)
        except (AcpRequestError, ProjectFolderError) as exc:
            result = {
                "error": {
                    "code": getattr(exc, "code", "project_folder"),
                    "message": str(exc),
                }
            }
        except Exception as exc:
            logger.exception(f"[ACP] {kind} failed")
            result = {
                "error": {"code": "internal", "message": str(exc) or type(exc).__name__}
            }
        reply = {
            "type": "acp_reply",
            "requestId": data.get("requestId"),
            "data": result or {},
        }
        if "history" in reply["data"]:  # can be many MB
            client.channel.send_text(await asyncio.to_thread(json.dumps, reply))
        else:
            client.channel.send_json(reply)

    @property
    def _agent(self) -> Any:
        return self._adapter.controller.agent

    def _session(self, client: _Client, data: Dict[str, Any]) -> Any:
        """The chat of a request: one this app opened."""
        session_id = str(data.get("sessionId") or "")
        session = self._agent.session_manager.get(session_id)
        if session_id not in client.sessions or session is None:
            raise AcpRequestError("session_unknown", "This chat is not open here.")
        return session

    async def _open(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """Open a chat in an app: an existing one, or with ``create`` a new
        one with the id the bridge gave it."""
        session_id = str(data.get("sessionId") or "")
        manager = self._agent.session_manager
        session = manager.get(session_id)
        created = False
        if session is not None:
            if not session.project_folder or session.type != SessionType.CHAT:
                # Not named as such: an app must not learn that it exists.
                raise AcpRequestError("session_unknown", "This chat does not exist.")
            folder = str(data.get("cwd") or "").strip()
            if folder and not await asyncio.to_thread(
                same_folder, folder, session.project_folder
            ):
                raise AcpRequestError(
                    "other_folder",
                    f"This chat works in {session.project_folder}. Open it there, "
                    "or start a new chat.",
                )
            await asyncio.to_thread(checked_project, session.project_folder)
            manager.log_project_instructions(session_id)
        else:
            if not data.get("create"):
                raise AcpRequestError("session_unknown", "This chat does not exist.")
            if not _SESSION_ID.match(session_id):
                raise AcpRequestError("bad_request", "The chat id is not valid.")
            project = await asyncio.to_thread(
                checked_project, data.get("cwd"), data.get("extraFolders") or ()
            )
            effort = data.get("reasoningEffort")
            session = self._agent.create_chat_session(
                reasoning_effort=ReasoningChoice(effort) if effort else None,
                project=project,
                session_id=session_id,
                opened_in=str(data.get("app") or "").strip()[:80] or "another app",
            )
            created = True

        client.sessions.add(session_id)
        if created:
            await self._adapter.broadcast_session_created(session)
        problems = await self._start_tool_servers(client, session, data)
        reply = {
            "created": created,
            "session": self._summary(session),
            "busy": session_id in self._agent.busy_sessions,
            "problems": problems,
            "commands": self.commands(),
            "reasoning": self._reasoning(session),
            "todos": manager.get_todos(session_id),
            "approvals": self._open_approvals(session_id),
            "messages": await self._outcomes(data.get("awaiting") or ()),
        }
        if data.get("history"):
            reply["history"] = await self._history(session_id)
        return reply

    async def _start_tool_servers(
        self, client: _Client, session: Any, data: Dict[str, Any]
    ) -> List[str]:
        servers = data.get("toolServers")
        if servers is None:
            return []
        problems = await tool_servers.open(
            session.id, servers, owner=client.owner, cwd=session.project_folder
        )
        if client not in self._clients.values():  # the app left meanwhile
            await tool_servers.release(client.owner)
        tool_servers.deliver(session.id)
        return problems

    async def _message(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """The user wrote in the app. The reply says that CraftBot has the
        message; ``message_settled`` says how it ended."""
        session = self._session(client, data)
        content = str(data.get("content") or "")
        message_id = str(data.get("clientId") or "")
        if not message_id:
            raise AcpRequestError("bad_request", "The message has no id.")
        is_command = CommandExecutor.handles(content)
        if is_command:
            name = content.split()[0].lower()
            if self._adapter.controller.command_registry.get(name) is None:
                # Text that starts with a path, not a command.
                is_command, content = False, f" {content}"
            elif name not in {f"/{c['name']}" for c in self.commands()}:
                raise AcpRequestError(
                    "command_not_offered", f"{name} works only in CraftBot itself."
                )
        self._submit(
            session.id,
            message_id,
            lambda: self._adapter.submit_from_app(
                content, data.get("attachments") or [], session.id, message_id
            ),
            Outcome.COMMAND if is_command else Outcome.FAILED,
        )
        return {}

    async def _answer(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """The user answered a question set in the app."""
        session = self._session(client, data)
        message_id = str(data.get("clientId") or "")
        self._submit(
            session.id,
            message_id,
            lambda: self._adapter._handle_question_response(
                session.id, str(data.get("messageId") or ""), data.get("answers")
            ),
            # Answered in a CraftBot window first: the run it started there
            # goes on, and the app has nothing more to wait for.
            Outcome.FINISHED,
        )
        return {}

    def _submit(
        self,
        session_id: str,
        message_id: str,
        work: Callable[[], Awaitable[Any]],
        untaken: Outcome,
    ) -> None:
        """Hand a message to the agent as its own task. ``untaken`` is how it
        ended when the agent did not take it: a slash command that is done.
        A message that comes twice (an app sends it again when it lost the
        connection before the answer) is handed on once."""
        outcomes = self._agent.message_outcomes
        if (
            message_id in self._submitting
            or outcomes.outcome_of(message_id)
            or self._agent.message_is_open(message_id)
        ):
            return
        self._submitting.add(message_id)

        async def submit() -> None:
            token = current_message_id.set(message_id)
            error = None
            try:
                await work()
            except Exception as exc:
                logger.exception("[ACP] A message could not be submitted")
                error = {"category": "internal", "message": str(exc)}
            finally:
                current_message_id.reset(token)
                self._submitting.discard(message_id)
            if outcomes.is_open(message_id) or outcomes.outcome_of(message_id):
                return
            if untaken is Outcome.FAILED and error is None:
                error = {"category": "internal", "message": "The message was not sent."}
            outcomes.settle(
                session_id, message_id, Outcome.FAILED if error else untaken, error
            )

        self._adapter.run_task(submit())

    async def _stop(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """The user stopped, in the app, the messages ``clientIds`` names."""
        session = self._session(client, data)
        ids = [str(message_id) for message_id in data.get("clientIds") or ()]
        return {"stopped": await self._agent.stop_messages(session.id, ids)}

    async def _approve(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        from app.ui_layer.settings.security_settings import answer_approval

        self._session(client, data)
        request_id = str(data.get("id") or "")
        if self._approvals.get(request_id) != data.get("sessionId"):
            return {}  # it ended meanwhile, in a CraftBot window
        answer_approval(request_id, str(data.get("decision") or ""))
        return {}

    async def _set_reasoning(
        self, client: _Client, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        session = self._session(client, data)
        await self._adapter.set_session_reasoning(session.id, data.get("effort"))
        return {"reasoning": self._reasoning(session)}

    async def _list(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """The chats that work in a project folder. Every other chat of the
        user is private: it is not in this list."""
        sessions = [
            s
            for s in self._agent.session_manager.list_sessions()
            if s.type == SessionType.CHAT and s.project_folder
        ]
        folder = str(data.get("cwd") or "").strip()
        if folder:

            def in_it() -> List[Any]:
                return [s for s in sessions if same_folder(s.project_folder, folder)]

            sessions = await asyncio.to_thread(in_it)
        return {"sessions": [self._summary(s) for s in sessions]}

    async def _close(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """The chat was closed in the app. The app has stopped its messages
        (``session_stop``). The chat stays, and so does work that is not of
        this app."""
        session = self._session(client, data)
        await tool_servers.close(session.id, owner=client.owner)
        client.sessions.discard(session.id)
        return {}

    async def _status(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        return self._state()

    async def _options(self, client: _Client, data: Dict[str, Any]) -> Dict[str, Any]:
        """What an app shows for a chat before its first message."""
        return {"commands": self.commands(), "reasoning": self._reasoning(None)}

    # ── what a chat looks like to an app ──

    @staticmethod
    def _summary(session: Any) -> Dict[str, Any]:
        return {
            "id": session.id,
            "title": session.title,
            "cwd": session.project_folder,
            "extraFolders": list(session.extra_folders),
            "lastActiveAt": session.last_active_at,
        }

    def commands(self) -> List[Dict[str, Any]]:
        """The slash commands an app may offer: these, and every skill."""
        from app.ui_layer.commands.builtin.skill_invoke import SkillInvokeCommand

        registry = self._adapter.controller.command_registry
        offered = []
        for command in registry.list_commands(include_hidden=True):
            skill = isinstance(command, SkillInvokeCommand)
            if not skill and command.name.lower() not in _COMMANDS:
                continue
            offered.append(
                {
                    "name": command.name.lstrip("/").lower(),
                    "description": command.description,
                    "hint": command.argument_hint if skill else "",
                }
            )
        return offered

    def _reasoning(self, session: Any) -> Dict[str, Any]:
        """The model in use and the reasoning levels the user can pick."""
        llm = self._agent.llm
        options = llm.reasoning_options()
        return {
            "model": llm.model,
            "choices": [c.value for c in options.choices] if options else [],
            "current": (session.reasoning_effort if session else None)
            or (options.default_level if options else None),
        }

    def _open_approvals(self, session_id: str) -> List[Dict[str, Any]]:
        from app.security.approvals import broker

        waiting = [r for r in broker.pending() if r["session_id"] == session_id]
        for request in waiting:
            self._approvals[request["id"]] = session_id
        return waiting

    async def _outcomes(self, message_ids: Any) -> Dict[str, Any]:
        """How the messages an app still waits for stand, after it connected
        again: open, ended (its outcome), or unknown (lost)."""
        outcomes = self._agent.message_outcomes
        found: Dict[str, Any] = {}
        if message_ids:
            # An app can be back before the work saved for the restart is.
            await self._agent.triggers_restored.wait()
        for message_id in map(str, message_ids):
            settled = outcomes.outcome_of(message_id)
            if settled is not None:
                found[message_id] = {
                    "state": settled.outcome.value,
                    "error": settled.error,
                }
            else:
                known = message_id in self._submitting or self._agent.message_is_open(
                    message_id
                )
                found[message_id] = {"state": "open" if known else "unknown"}
        return found

    async def _history(self, session_id: str) -> List[Dict[str, Any]]:
        """The chat as frames, oldest first: its messages and its steps."""
        from app.usage import get_action_storage, get_chat_storage

        await self._adapter.controller.flush_session(session_id)
        messages, items = await asyncio.gather(
            asyncio.to_thread(
                get_chat_storage().get_recent_messages, session_id, _HISTORY_MESSAGES
            ),
            asyncio.to_thread(
                get_action_storage().get_items, session_id, _HISTORY_ACTIONS
            ),
        )

        def frames() -> List[Dict[str, Any]]:
            found = [
                (m.timestamp, {"type": "chat_message", "data": self._with_files(shown)})
                for m in messages
                for shown in [self._adapter.stored_message(m)]
            ]
            found += [
                (
                    i.created_at,
                    {"type": "action_add", "data": self._with_details(shown)},
                )
                for i in items
                for shown in [self._adapter.stored_item(i)]
            ]
            found.sort(key=lambda frame: frame[0])
            return [frame for _, frame in found]

        return await asyncio.to_thread(frames)


_HANDLERS: Dict[str, Callable[..., Any]] = {
    "session_open": AcpClients._open,
    "session_close": AcpClients._close,
    "session_list": AcpClients._list,
    "session_stop": AcpClients._stop,
    "session_reasoning_set": AcpClients._set_reasoning,
    "message": AcpClients._message,
    "options": AcpClients._options,
    "question_response": AcpClients._answer,
    "security_approval_response": AcpClients._approve,
    "status": AcpClients._status,
}

__all__ = ["CLIENT", "PROTOCOL", "AcpClients"]
