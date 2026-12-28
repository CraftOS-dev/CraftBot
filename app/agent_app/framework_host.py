"""Native conversations and recoverable install jobs over the upstream CLI."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_core.core.session import MAIN_SESSION_ID, SessionType

from app.agent_app import framework
from app.agent_app.framework_commands import command, context_note
from app.agent_app.framework_store import HostStore, app_key
from app.subagent.definitions.framework_walk_verify import PASS, VERDICTS

_host = None

# What a builder works with, from its first turn to every reply that resumes it.
BUILD_ACTION_SETS = ("agent_app", "a2app", "file_operations", "shell", "mini_browser")


async def no_ui_change():
    """The framework host also runs without a browser client."""


def get_host():
    return _host


def session_title(request):
    """A session's name from the work it was started for."""
    text = " ".join(request.split())
    return text if len(text) <= 48 else text[:48].rsplit(" ", 1)[0] + "..."


class FrameworkHost:
    def __init__(self, agent, changed=None, store=None):
        global _host
        self.agent = agent
        self.changed = changed or no_ui_change
        # Sends a message to every browser window; None without a browser.
        self.broadcast = None
        from app.agent_app.framework_origins import RequestOrigins

        # What is done in each app, by the session it is done in.
        self.origins = RequestOrigins()
        self.store = store or HostStore()
        self.jobs = {}
        self.verification_runs = {}
        self.restoring = None
        self.closing = False
        self.resetting = False
        from app.agent_app.framework_bridge import FrameworkBridge

        self.bridge = FrameworkBridge(self)
        from app.agent_app.framework_connections import FrameworkConnections

        self.connections = FrameworkConnections(self)
        from app.agent_app.framework_maintenance import FrameworkMaintenance
        from app.agent_app.framework_sharing import FrameworkSharing

        self.maintenance = FrameworkMaintenance(self)
        self.sharing = FrameworkSharing(self)
        from app.agent_app.framework_view_relay import FrameworkViews

        # The relay each app is framed through in CraftBot's own view.
        self.views = FrameworkViews(self)
        from app.agent_app.framework_build_feed import BuildFeed

        # The construction dock's picture of each build in progress.
        self.feed = BuildFeed(self)
        _host = self
        for job in self.store.all("install"):
            if job["status"] == "running":
                job.update(
                    status="interrupted",
                    error="CraftBot restarted. Inspect the destination and registry before retrying; installation was not replayed.",
                )
                self.store.put("install", job["id"], job)

    async def selected(self, path, app_id, *, allow_missing=False):
        result = await framework.list_apps()
        if result["status"] != "success":
            raise RuntimeError(result["message"])
        row = next(
            (
                r
                for r in result["data"]["apps"]
                if r["path"] == path and r["id"] == app_id
            ),
            None,
        )
        if row is None or (row.get("status") == "missing" and not allow_missing):
            raise ValueError(
                "The selected app is no longer registered at this location."
            )
        return row

    async def known(self, path, app_id):
        """An app as CraftBot's app list last had it, to read about it at once.
        Whatever changes an app asks the framework afresh (selected)."""
        return framework.last_listed(path, app_id) or await self.selected(path, app_id)

    async def reset_apps(self):
        """Apply the selected Agent Apps reset through the existing CLI flow."""
        if self.resetting:
            raise RuntimeError("Agent Apps reset is already running.")
        self.resetting = True
        deleted, failures = 0, []
        try:
            # A pending install must not register another app after the snapshot.
            jobs = [*self.jobs.values(), *self.verification_runs.values()]
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            pending = [
                session.id
                for session in list(self.agent.session_manager.sessions.values())
                if getattr(session, "agent_app_framework_pending", False)
            ]
            for sid in pending:
                await self.agent.request_run_stop(sid)
            snapshot = await framework.list_apps()
            if snapshot["status"] != "success":
                raise RuntimeError(snapshot["message"])
            cli = await asyncio.to_thread(framework.configured_cli)
            for row in snapshot["data"]["apps"]:
                try:
                    key = app_key(cli.home, row["path"], row["id"])
                    sessions = [
                        session.id
                        for session in list(
                            self.agent.session_manager.sessions.values()
                        )
                        if getattr(session, "agent_app_framework_key", None) == key
                    ]
                    for run in list(self.bridge.runs.values()):
                        if run["grantKey"] == key:
                            await self.bridge.terminate(run, "app_removed", settle=True)
                    for sid in sessions:
                        await self.agent.request_run_stop(sid)
                    if row.get("connection"):
                        await self.disconnect(row["path"], row["id"])
                        deleted += 1
                        for sid in sessions:
                            await self.agent.delete_session(sid)
                        continue
                    result = await self.request(
                        {
                            "operation": "manage",
                            "verb": "forget"
                            if row["status"] == "missing"
                            else "remove",
                            "path": row["path"],
                            "appId": row["id"],
                            "confirm": row["id"],
                            "stopFirst": True,
                        }
                    )
                    if (
                        result["status"] != "success"
                        or (result.get("data") or {}).get("ok") is not True
                    ):
                        raise RuntimeError(
                            result.get("stderr")
                            or result.get("message")
                            or "Removal failed."
                        )
                    deleted += 1
                    for sid in sessions:
                        await self.agent.delete_session(sid)
                except Exception as error:
                    failures.append(f"{row.get('name') or row['id']}: {error}")
            for sid in pending:
                session = self.agent.session_manager.get(sid)
                if session and session.agent_app_framework_pending:
                    await self.agent.delete_session(sid)
            return {"deleted": deleted, "failures": failures}
        finally:
            self.resetting = False
            await self.changed()

    async def startup(self):
        """Restore explicit startup preferences without invoking an agent."""
        # Older creation workflows were ordinary chats until scaffolding. Move
        # only those recorded by this host; titles alone never establish ownership.
        for note in self.store.all("conversation"):
            session = self.agent.session_manager.get(note.get("sessionId"))
            if (
                session is not None
                and session.type == SessionType.CHAT
                and not note.get("appId")
                and note.get("path")
                and not session.agent_app_project_id
                and not session.agent_app_framework_key
            ):
                creation = self.store.get("creation", session.id) or {}
                self.agent.session_manager.mark_framework_creation(
                    session.id, creation.get("name") or "New app"
                )
        try:
            cli = await asyncio.to_thread(framework.configured_cli)
        except Exception:
            return  # Discovery reports a missing CLI; ordinary chat still works.
        inventory = await framework.list_apps()
        # Repair interrupted/re-scaffolded creations before a running app clears
        # their build state. The old builder (and its history) remains the owner.
        for row in (inventory.get("data") or {}).get("apps", []):
            if row.get("status") == "missing" or row.get("connection"):
                continue
            builder = self._building_conversation(row["path"], cli.home)
            if (
                builder
                and builder.agent_app_framework_key
                and builder.agent_app_framework_key
                != app_key(cli.home, row["path"], row["id"])
            ):
                await self.attach(row["path"], row["id"])
        # Older receipts predate the construction screen. A promoted, verified
        # build is no longer under construction even if its live app was stopped.
        rows = (inventory.get("data") or {}).get("apps", [])
        conversations = self.store.all("conversation")
        for creation in self.store.all("creation"):
            path = creation.get("path")
            if not path:
                continue
            note = next((n for n in conversations if n.get("path") == path), None)
            if not note or note.get("home") != str(cli.home):
                continue
            running = any(
                row["path"] == path and row.get("status") == "running" for row in rows
            )
            if "building" in creation and not running:
                continue
            promoted = (self.verification(path) or {}).get(
                "verdict"
            ) == PASS and not self.gate_stamp(path)
            creation["building"] = not (running or promoted)
            self.store.put("creation", note["sessionId"], creation)
        registered = (
            {
                (row["path"], row["id"])
                for row in (inventory.get("data") or {}).get("apps", [])
                if row.get("status") != "missing"
            }
            if inventory.get("status") == "success"
            else set()
        )
        for attachment in self.store.all("attachment"):
            if attachment.get("home") != str(cli.home):
                continue
            if attachment.get("connection") or not (
                attachment.get("autoStart", True) or attachment.get("maintenanceResume")
            ):
                continue
            if (attachment["path"], attachment["appId"]) not in registered:
                continue
            if self._building_conversation(attachment["path"], cli.home):
                continue
            try:
                row = await self.selected(attachment["path"], attachment["appId"])
                if row["status"] != "running":
                    result = await framework.change_app_state(
                        row["path"], row["id"], "start", reason="auto-start"
                    )
                    if result["status"] != "success":
                        raise RuntimeError(
                            result.get("message", "The app did not start.")
                        )
                attachment = await self.attach(row["path"], row["id"])
                attachment.pop("startError", None)
                attachment.pop("maintenanceResume", None)
            except Exception as error:
                attachment = (
                    self.store.get("attachment", attachment["key"]) or attachment
                )
                attachment["startError"] = str(error)
            self.store.put("attachment", attachment["key"], attachment)
        await self.bridge.restore()
        self.maintenance.start()
        await self.changed()

    async def attach(self, path, app_id, row=None):
        """CraftBot's own record of an app: its preferences and permissions.
        `row` is the app as just listed, when the caller has it.

        Opening an app starts no conversation. An app has any number of
        sessions the user started (new_session) and one main session, where its
        own requests go (main_session). An app built here has the conversation
        its builder worked in as its main one, bound to it here once it exists."""
        row = row or await self.selected(path, app_id)
        cli = await asyncio.to_thread(framework.configured_cli)
        key = app_key(cli.home, path, app_id)
        previous = self.store.get("attachment", key) or {}
        connection = row.get("connection")
        previous_connection = previous.get("connection") or {}
        if connection and any(
            previous_connection.get(k) != connection.get(k)
            for k in ("credentialId", "principal")
        ):
            await self.connections.stop_pump(path)
            for run in list(self.bridge.runs.values()):
                if run["path"] == path:
                    await self.bridge.terminate(run, "access_changed", settle=False)
            if previous_connection.get("principal") != connection.get("principal"):
                # A different account must not inherit this account's chats.
                self.agent.session_manager.unlink_app(key)
                previous = (
                    {"uiTheme": previous["uiTheme"]} if "uiTheme" in previous else {}
                )
        # A creation owns its conversation before and throughout scaffolding.
        # Re-scaffolding can change the upstream ID without creating a new build.
        builder = (
            None
            if row.get("connection")
            else self._building_conversation(path, cli.home)
        )
        old_key = getattr(builder, "agent_app_framework_key", None)
        if builder and old_key != key:
            self.agent.session_manager.bind_framework_app(
                builder.id, key, previous_key=old_key
            )
        value = {
            "autoStart": True,
            **previous,
            "key": key,
            "home": str(cli.home),
            "path": path,
            "appId": app_id,
            "name": row["name"],
            "observedStatus": row.get("status"),
            "observedPort": row.get("port"),
        }
        if row.get("connection"):
            previous_connection = previous.get("connection") or {}
            value.update(
                connection=row["connection"], autoStart=False, ownerToolsAllowed=False
            )
            if previous_connection.get("credentialId") != row["connection"].get(
                "credentialId"
            ):
                value["tasksAllowed"] = False
        creation = (self.store.get("creation", builder.id) if builder else None) or {}
        if "uiTheme" not in value and creation.get("uiTheme"):
            value["uiTheme"] = creation["uiTheme"]
        attachment_changed = value != previous
        if attachment_changed:
            self.store.put("attachment", key, value)
        if builder:
            note = {
                "path": path,
                "appId": app_id,
                "home": str(cli.home),
                "sessionId": builder.id,
            }
            if self.store.get("conversation", builder.id) != note:
                self.store.put("conversation", builder.id, note)
                attachment_changed = True
        if old_key and old_key != key:
            # Retire stale startup/bridge permissions; never transfer them to
            # the replacement identity. Conversation history stays in place.
            self.store.delete("attachment", old_key)
        build_finished = bool(
            creation.get("building") and row.get("status") == "running"
        )
        if build_finished:
            # Scaffolding and a dev server are not delivery. The registry's
            # verified live status ends the original construction view.
            self.store.put("creation", builder.id, {**creation, "building": False})
        if attachment_changed or build_finished:
            await self.changed()
        return value

    def app_key(self, path, app_id):
        """An app's identity in this CraftBot profile, as sessions carry it."""
        if any(not isinstance(v, str) or not v for v in (path, app_id)):
            raise ValueError("Select an Agent App.")
        return app_key(framework.home(), path, app_id)

    async def new_session(self, path, app_id, title=""):
        """Start a session in an app."""
        session = self.agent.session_manager.create_session(
            session_type=SessionType.AGENT_APP,
            title=title,
            agent_app_framework_key=self.app_key(path, app_id),
        )
        await self.changed()
        return session

    def main_session(self, row):
        """An app's main session, made with the first request that needs it."""
        manager = self.agent.session_manager
        key = self.app_key(row["path"], row["id"])
        return manager.app_main_session(key) or manager.create_session(
            session_type=SessionType.AGENT_APP,
            title=row["name"],
            agent_app_framework_key=key,
            agent_app_main=True,
        )

    def request_session(self, row, capability, began=None):
        """The session an app's request is worked in: the one it began in, else
        the one the user chose for this kind of request, else the app's main
        session."""
        key = self.app_key(row["path"], row["id"])
        if began and began.session_id:
            session = self._visible_session(began.session_id)
            # The app's page names its session itself, so only a session that
            # shows the app counts.
            if session and (began.window is None or key in session.linked_app_keys):
                return session
        chosen = (self.store.get("attachment", key) or {}).get("requestSessions", {})
        return self._visible_session(chosen.get(capability)) or self.main_session(row)

    def _visible_session(self, session_id):
        session = self.agent.session_manager.get(session_id) if session_id else None
        if session and not session.archived and session.type != SessionType.MEMORY:
            return session
        return None

    async def choose_request_session(self, path, app_id, capability, session_id):
        """Send one kind of an app's requests to a session from now on; to the
        app's main session when session_id is None."""
        row = await self.selected(path, app_id)
        if not row.get("connection"):
            from app.agent_app.framework_app_info import jobs

            known = [job["name"] for job in await asyncio.to_thread(jobs, path)]
            if capability not in known:
                raise ValueError(
                    f"{row['name']} makes no request named {capability!r}. "
                    f"It makes: {', '.join(known) or 'none'}."
                )
        attachment = await self.attach(path, app_id)
        chosen = dict(attachment.get("requestSessions", {}))
        chosen.pop(capability, None)
        if session_id:
            chosen[capability] = session_id
        self.store.put(
            "attachment", attachment["key"], {**attachment, "requestSessions": chosen}
        )
        return chosen

    def _building_conversation(self, path, home):
        """Resolve the single unfinished creation owned by this profile/folder."""
        candidates = []
        for note in self.store.all("conversation"):
            sid = note.get("sessionId")
            creation = self.store.get("creation", sid) if sid else None
            if not creation or not creation.get("building"):
                continue
            if (
                not note.get("home")
                or not note.get("path")
                or not creation.get("path")
                or Path(note["home"]).resolve() != Path(home).resolve()
                or Path(note["path"]).resolve() != Path(path).resolve()
                or Path(creation["path"]).resolve() != Path(path).resolve()
            ):
                continue
            session = self.agent.session_manager.get(sid)
            if (
                session is None
                or session.id == MAIN_SESSION_ID
                or session.type != SessionType.AGENT_APP
                or session.agent_app_project_id
                or self.store.get("verification_session", sid)
            ):
                continue
            bound = session.agent_app_framework_key
            if bound and bound != app_key(home, path, note.get("appId")):
                continue
            candidates.append(session)
        if len(candidates) > 1:
            raise ValueError(
                "More than one unfinished creation owns this app directory."
            )
        return candidates[0] if candidates else None

    def build_info(self, session):
        """CraftBot presentation state; the framework still owns app lifecycle."""
        if session.type != SessionType.AGENT_APP:
            return None
        creation = self.store.get("creation", session.id) or {}
        if not (session.agent_app_framework_pending or creation.get("building")):
            return None
        return {
            "building": True,
            "verifying": session.agent_app_framework_key in self.verification_runs,
            "todos": [todo.to_dict() for todo in session.todos],
            # The checkpoint the build opened last: what the build view shows
            # while it waits for the person, restored after a reload.
            "checkpoint": self.store.get("checkpoint", session.id),
        }

    def build_resume(self, session):
        """A reply to a build in progress carries it on with its own skill and tools.

        Run-scoped skills are unloaded when a run ends, and a build stops for
        the person at each checkpoint, so the reply that resumes it brings
        them back."""
        creation = self.store.get("creation", session.id) or {}
        activity = creation.get("activity")
        if not creation.get("building") or activity not in {"creator", "importer"}:
            return None
        return {
            "workflow_skills": [f"framework-{activity}"],
            "workflow_action_sets": list(BUILD_ACTION_SETS),
        }

    async def checkpoint_seen(self, session_id, path, checkpoint, *, opened):
        """Record a checkpoint the builder's command returned.

        True when it was just opened for the build dialog, so the builder's
        turn ends there: the person answers in CraftBot, and the answer comes
        back as their message."""
        creation = self.store.get("creation", session_id) or {}
        if (
            not creation.get("path")
            or not isinstance(checkpoint, dict)
            or Path(path).resolve() != Path(creation["path"]).resolve()
        ):
            return False
        self._remember_checkpoint(session_id, checkpoint)
        await self.changed()
        return (
            opened
            and checkpoint.get("status") == "pending"
            and checkpoint.get("shown") == "ui"
        )

    def _remember_checkpoint(self, session_id, checkpoint):
        if isinstance(checkpoint, dict) and checkpoint.get("id"):
            self.store.put(
                "checkpoint",
                session_id,
                {
                    key: checkpoint.get(key)
                    for key in ("id", "kind", "round", "status", "shown", "createdAt")
                },
            )

    def _build_path(self, session_id):
        creation = self.store.get("creation", session_id) or {}
        if not creation.get("building") or not creation.get("path"):
            raise ValueError("This app is no longer being built.")
        return creation["path"]

    async def _checkpoint_cli(self, args):
        cli = await asyncio.to_thread(framework.configured_cli)
        result = await cli.run("agent-app", args, cwd=cli.package_dir, timeout=60)
        doc = result.json()
        return result, doc if isinstance(doc, dict) else {}

    async def checkpoint(self, session_id):
        """What the build is waiting for: the questions, or Part A as text."""
        path = self._build_path(session_id)
        result, doc = await self._checkpoint_cli([path, "checkpoint", "show"])
        if not result.ok:
            raise RuntimeError(
                doc.get("error")
                or result.stderr.strip()
                or "This step could not be read."
            )
        before = self.store.get("checkpoint", session_id)
        self._remember_checkpoint(session_id, doc.get("checkpoint"))
        # The build moved on since the view last heard (the person answered
        # in chat, say): the view shows what is waiting now.
        if self.store.get("checkpoint", session_id) != before:
            await self.changed()
        return doc

    async def checkpoint_reply(self, data):
        """Record the person's reply through the CLI and give it to the builder as their message."""
        session_id = data.get("sessionId")
        path = self._build_path(session_id)
        result, doc = await self._checkpoint_cli([path, "checkpoint", "show"])
        current = doc.get("checkpoint") if result.ok else None
        if (
            not isinstance(current, dict)
            or current.get("id") != data.get("id")
            or current.get("status") != "pending"
        ):
            return {
                "ok": False,
                "reason": "moved",
                "error": "The build has moved past this step.",
            }
        part_a = data.get("partA")
        changes = (
            (data.get("changes") or "").strip()
            if isinstance(data.get("changes"), str)
            else ""
        )
        with TemporaryDirectory(prefix="craftbot-part-a-") as tmp:
            edit = []
            if isinstance(part_a, str) and part_a.strip():
                # Part A travels as a file: it can be longer than a command line may be.
                (Path(tmp) / "part-a.md").write_text(part_a, encoding="utf-8")
                edit = ["--part-a", str(Path(tmp) / "part-a.md")]
            if data.get("approve") is True:
                args = [path, "checkpoint", "approve", "--by", "CraftBot", *edit]
            elif changes:
                args = [path, "checkpoint", "answer", "--changes", changes, *edit]
            elif isinstance(data.get("answers"), list):
                args = [
                    path,
                    "checkpoint",
                    "answer",
                    "--json",
                    json.dumps({"answers": data["answers"]}),
                ]
            else:
                raise ValueError("Answer the questions, or say what to change.")
            result, doc = await self._checkpoint_cli(args)
        if not result.ok:
            return {
                "ok": False,
                "reason": doc.get("reason"),
                "error": doc.get("error")
                or result.stderr.strip()
                or "That did not go through.",
                "problems": doc.get("problems") or [],
            }
        self._remember_checkpoint(session_id, doc.get("checkpoint"))
        self.feed.person_replied(session_id, doc.get("checkpoint"))
        if isinstance(doc.get("message"), str):
            ui = getattr(self.agent, "ui_controller", None)
            if ui is not None:
                await ui.submit_message(
                    doc["message"], "framework", session_id=session_id
                )
            else:
                await self.agent._handle_chat_message(
                    {
                        "text": doc["message"],
                        "sender": {"id": "framework", "type": "user"},
                        "session_id": session_id,
                    }
                )
        await self.changed()
        return {"ok": True, "checkpoint": self.store.get("checkpoint", session_id)}

    async def disconnect(self, path, app_id):
        from app.agent_app.framework_connections import is_connection

        if not is_connection(path):
            raise ValueError("Select a URL-connected app.")
        await self.selected(path, app_id)
        cli = await asyncio.to_thread(framework.configured_cli)
        key = app_key(cli.home, path, app_id)
        grant = self.store.get("attachment", key)
        if grant:
            await self.bridge.consent(path, app_id, False)
        await self.connections.stop_pump(path)
        result = await command("a2app", [path, "logout"])
        if result["status"] != "success":
            raise RuntimeError(
                result.get("stderr") or "The app could not be disconnected."
            )
        await self.changed()
        return {
            "status": "success",
            "data": {"ok": True, "removed": {"id": app_id, "path": path}},
        }

    async def workflow(
        self,
        activity,
        request,
        path=None,
        app_id=None,
        *,
        creation=None,
        parent_session_id=None,
    ):
        if self.resetting:
            raise RuntimeError("Wait for the Agent Apps reset to finish.")
        from app.agent_app.framework_connections import is_connection

        if is_connection(path):
            raise ValueError(
                "Connected apps can be used here; modify their code on their host."
            )
        activities = {
            "create": "creator",
            "modify": "modify",
            "import": "importer",
            "convert": "importer",
            "verify": "walk-verify",
        }
        if (
            activity not in activities
            or not isinstance(request, str)
            or not request.strip()
        ):
            raise ValueError("Choose an activity and describe the request.")
        if creation is not None:
            if (
                activity != "create"
                or not isinstance(creation, dict)
                or not isinstance(creation.get("name"), str)
                or not creation["name"].strip()
                or len(creation["name"]) > 200
                or "\0" in creation["name"]
                or not isinstance(creation.get("authMode"), str)
                or creation.get("authMode") not in {"none", "multi-user"}
            ):
                raise ValueError("Choose an app name and supported access mode.")
            from app.agent_app.framework_maintenance import validate_ui_theme

            creation = {
                "name": creation["name"].strip(),
                "authMode": creation["authMode"],
                "uiTheme": validate_ui_theme(
                    {"themeId": creation.get("uiTheme") or "craftbot"}
                ),
            }
        cli = await asyncio.to_thread(framework.configured_cli)
        new_app = activity in {"create", "import", "convert"} and not path
        if new_app:
            path = str(cli.home / "apps" / f"craftbot-{uuid.uuid4().hex[:12]}")
        stamp = None
        if activity == "verify":
            if not path or not app_id:
                raise ValueError("Select a registered candidate to verify.")
            stamp = self.gate_stamp(path)
            if not stamp or not stamp.get("budgetChecked"):
                raise ValueError(
                    "Validate the running candidate first; independent verification needs its completed gate pass."
                )
            row = await self.selected(path, app_id)
            # Selection yields to registry IO. Reset/shutdown may have begun
            # after the initial workflow guard and canceled its job snapshot.
            if self.resetting or self.closing:
                raise RuntimeError(
                    "Verification cannot start during reset or shutdown."
                )
            if parent_session_id:
                from app.agent_app.framework_verification import run_verification

                key = app_key(cli.home, path, app_id)
                if key in self.verification_runs:
                    raise RuntimeError(
                        "Independent verification is already running for this app."
                    )
                task = asyncio.create_task(
                    run_verification(self, row, stamp, request, parent_session_id)
                )
                self.verification_runs[key] = task
                try:
                    return await task
                finally:
                    self.verification_runs.pop(key, None)
                    if not self.closing:
                        await self.changed()
            # Browser/API requests queue the work in a session of the app. That
            # agent invokes the same action and awaits its child; the
            # HTTP/WebSocket request itself never waits for a walk.
            session = await self.new_session(path, app_id, session_title(request))
            from app.triggers.service import TriggerSpec
            from app.triggers.sources import TriggerSource

            await self.agent.trigger_service.emit(
                TriggerSpec(
                    source=TriggerSource.FRAMEWORK_WORKFLOW,
                    session_id=session.id,
                    description=(
                        f"Run agent_app_framework_workflow with activity='verify', path={path!r}, app_id={app_id!r}. "
                        f"It runs an independent subagent and returns the verdict in the same action. Requested checks: {request}"
                    ),
                    payload={
                        "workflow_skills": [],
                        "workflow_action_sets": ["agent_app"],
                        "run_source": "framework_workflow",
                    },
                )
            )
            await self.changed()
            return {"sessionId": session.id, "path": path, "queued": True}
        if path and app_id:
            await self.attach(path, app_id)
            # Work asked for in one of the app's own sessions goes on there.
            parent = self.agent.session_manager.get(parent_session_id)
            session = (
                parent
                if parent is not None
                and parent.agent_app_framework_key == self.app_key(path, app_id)
                else await self.new_session(path, app_id, session_title(request))
            )
        else:
            session = self.agent.session_manager.create_session(
                session_type=SessionType.AGENT_APP if new_app else SessionType.CHAT,
                title=(creation or {}).get(
                    "name", "New app" if activity == "create" else "Imported app"
                )
                if new_app
                else f"Agent App: {activity}",
                agent_app_framework_pending=new_app,
            )
        if path:
            self.store.put(
                "conversation",
                session.id,
                {
                    "path": path,
                    "appId": app_id,
                    "home": str(cli.home),
                    "sessionId": session.id,
                },
            )
        if new_app:
            self.store.put(
                "creation",
                session.id,
                {
                    "path": path,
                    **(creation or {}),
                    "building": True,
                    "activity": activities[activity],
                    # CraftBot's build view shows this build's questions and
                    # requirements review (the Build dialog, then the app's view).
                    "checkpoints": "ui",
                },
            )
        from app.triggers.service import TriggerSpec
        from app.triggers.sources import TriggerSource

        prompt = (
            f"Use the unchanged framework-{activities[activity]} skill.\n{request}\n"
        )
        if activity == "create":
            prompt += "The destination below is allocated but DOES NOT EXIST yet. Discover the blueprints and scaffold it with the existing CLI before following the creator workflow.\n"
            if creation:
                prompt += "CraftBot binds the selected name and access mode to this destination's scaffold command. Use agent_app_command for scaffolding; do not replace the user's selections.\n"
            prompt += "CraftBot's build view shows this build's checkpoints (your questions, then the requirements review): its scaffold command adds --checkpoints ui.\n"
        elif new_app:
            prompt += "The destination below is allocated but DOES NOT EXIST yet. Use it for adoption/conversion (or --into when installing) so this app keeps this conversation. Follow the importer skill to choose the appropriate route with the user.\n"
        if path:
            prompt += context_note(path, app_id or "new app")
        await self.agent.trigger_service.emit(
            TriggerSpec(
                source=TriggerSource.FRAMEWORK_WORKFLOW,
                session_id=session.id,
                description=prompt,
                payload={
                    "workflow_skills": [f"framework-{activities[activity]}"],
                    "workflow_action_sets": list(BUILD_ACTION_SETS),
                    "run_source": "framework_workflow",
                },
            )
        )
        await self.changed()
        return {"sessionId": session.id, "path": path}

    def scaffold_arguments(self, session_id, args):
        """Carry explicit form choices into the unchanged CLI's scaffold flags."""
        creation = self.store.get("creation", session_id) if session_id else None
        if not creation or Path(args[0]).resolve() != Path(creation["path"]).resolve():
            return args
        result = list(args)
        bound = []
        if "name" in creation and "authMode" in creation:
            bound += [
                ("--name", creation["name"]),
                ("--auth-mode", creation["authMode"]),
            ]
        # CraftBot's build view is where this build stops for the person.
        if creation.get("checkpoints") == "ui":
            bound.append(("--checkpoints", "ui"))
        for flag, value in bound:
            if flag in result:
                at = result.index(flag)
                if at + 1 >= len(result) or result[at + 1] != value:
                    raise ValueError(f"Use the user's selected {flag}: {value}")
            else:
                result.extend([flag, value])
        return result

    @staticmethod
    def gate_stamp(path):
        try:
            return json.loads(
                (Path(path) / ".a2app" / "gate-pass.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return None

    def verification(self, path):
        return self.store.get("verification", str(Path(path).resolve()))

    def report_verification(self, session_id, verdict, evidence):
        assignment = self.store.get("verification_session", session_id)
        if not assignment:
            raise PermissionError(
                "Only the assigned independent verifier can record this verdict."
            )
        if (
            assignment.get("mode") == "subagent"
            and assignment.get("status") != "running"
        ):
            raise PermissionError("This verification subagent has already ended.")
        if (
            verdict not in VERDICTS
            or not isinstance(evidence, str)
            or not evidence.strip()
        ):
            raise ValueError("A verifier verdict and supporting evidence are required.")
        if (
            verdict == PASS
            and self.gate_stamp(assignment["path"]) != assignment["stamp"]
        ):
            raise ValueError(
                "The validation stamp changed during verification. Verify the current candidate again."
            )
        result = {
            **assignment,
            "sessionId": session_id,
            "verdict": verdict,
            "evidence": evidence,
            "at": time.time(),
        }
        self.store.put("verification", str(Path(assignment["path"]).resolve()), result)
        return result

    def require_verified(self, path):
        result = self.verification(path)
        # Compare upstream's fingerprint, not the whole pass: validate rewrites
        # the pass's timestamp even when the code is unchanged.
        current = (self.gate_stamp(path) or {}).get("fingerprint")
        if (
            not result
            or result.get("verdict") != PASS
            or not current
            or result["stamp"].get("fingerprint") != current
        ):
            raise ValueError(
                "Independent verification has not passed for this validation stamp. Run agent_app_framework_workflow(activity='verify') to await the independent verification subagent before promotion."
            )

    async def verification_reported(self, result):
        """Return the independent result to its builder through the normal queue."""
        if result.get("mode") == "subagent":
            return  # The waiting parent receives the result as its action output.
        builder = result.get("builderSessionId")
        if not builder or not self.agent.session_manager.get(builder):
            return
        from app.triggers.service import TriggerSpec
        from app.triggers.sources import TriggerSource

        await self.agent.trigger_service.emit(
            TriggerSpec(
                source=TriggerSource.FRAMEWORK_WORKFLOW,
                session_id=builder,
                description=f"Independent verification for {result['path']} returned {result['verdict']}. Evidence: {result['evidence']}\nContinue the framework workflow. A pass authorizes promotion only while its validation stamp remains current; successful serving is required before announcing delivery. For defects, repair and request a new independent verification. For incomplete/blocked, explain the remaining check or blocker without claiming readiness.",
                payload={
                    "workflow_skills": [],
                    "workflow_action_sets": ["agent_app", "a2app", "mini_browser"],
                    "run_source": "framework_workflow",
                },
                dedup_key=f"framework-verdict:{result['sessionId']}:{result['at']}",
            )
        )
        await self.changed()

    async def snapshot(self):
        cli = await asyncio.to_thread(framework.configured_cli)
        return {
            "migrations": [
                m for m in self.store.all("migration") if m.get("home") == str(cli.home)
            ],
            "attachments": [
                a
                for a in self.store.all("attachment")
                if a.get("home") == str(cli.home)
            ],
            "jobs": [
                j for j in self.store.all("install") if j.get("home") == str(cli.home)
            ],
            "deliveries": [
                d for d in self.store.all("delivery") if d.get("home") == str(cli.home)
            ][-50:],
        }

    async def start_install(self, request, request_id):
        if self.resetting:
            raise RuntimeError("Wait for the Agent Apps reset to finish.")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 100:
            raise ValueError("An install request ID is required.")
        if bool(request.get("id")) == bool(request.get("from")):
            raise ValueError("Choose one catalogue ID or package source.")
        cli = await asyncio.to_thread(framework.configured_cli)
        args = ["install"]
        if request.get("id"):
            if str(request["id"]).startswith("-"):
                raise ValueError("Invalid catalogue ID.")
            args.append(str(request["id"]))
        else:
            args.extend(["--from", str(request["from"])])
        for field in ("source", "into", "name"):
            if request.get(field):
                args.extend([f"--{field}", str(request[field])])
        for key, value in (request.get("set") or {}).items():
            args.extend(["--set", f"{key}={value}"])
        if request.get("noStart") is True:
            args.append("--no-start")
        args.append("--events")
        job = {
            "id": request_id,
            "home": str(cli.home),
            "request": request,
            "status": "running",
            "steps": [],
            "startedAt": time.time(),
            "result": None,
        }
        if not self.store.insert("install", request_id, job):
            previous = self.store.get("install", request_id)
            if previous["request"] != request or previous["home"] != str(cli.home):
                raise ValueError(
                    "This request ID was already used for another installation."
                )
            return previous
        self.jobs[request_id] = asyncio.create_task(self._install(cli, args, job))
        return job

    async def _install(self, cli, args, job):
        def line(text):
            try:
                event = json.loads(text)
            except ValueError:
                return
            if not isinstance(event, dict):
                return
            if event.get("event") == "step":
                job["steps"] = [
                    s for s in job["steps"] if s.get("step") != event.get("step")
                ][-30:] + [event]
            elif event.get("event") == "result":
                job["result"] = event
            else:
                return
            self.store.put("install", job["id"], job)

        try:
            result = await cli.run(
                "agent-app",
                args,
                cwd=cli.package_dir,
                timeout=3600,
                on_stdout_line=line,
            )
            doc = job["result"] or {}
            job.update(
                status="success" if result.ok and doc.get("ok") else "error",
                stderr=result.stderr,
                exitCode=result.code,
            )
            if not doc:
                job["error"] = (
                    result.stderr
                    or "Installation ended without a result. Inspect before retrying."
                )
            # A failed gate can leave a repairable registered app. Attach it too,
            # without turning a failed/unchecked gate into a ready announcement.
            if doc.get("dir") and doc.get("id"):
                try:
                    await self.attach(doc["dir"], doc["id"])
                except Exception as exc:
                    job["linkError"] = str(exc)
        except asyncio.CancelledError:
            job.update(
                status="interrupted",
                error="Installation interrupted; inspect the registry and destination before retrying.",
            )
            raise
        except Exception as exc:
            job.update(status="error", error=str(exc))
        finally:
            job["endedAt"] = time.time()
            self.store.put("install", job["id"], job)
            self.jobs.pop(job["id"], None)
            if not self.closing:
                await self.changed()

    async def request(self, data):
        from app.agent_app import framework_app_info as app_info

        operation = data.get("operation")

        if operation == "connect":
            if self.resetting:
                raise RuntimeError("Wait for the Agent Apps reset to finish.")
            return await self.connections.start(
                data.get("url", ""), data.get("embedder", "")
            )
        if operation == "connect_status":
            return self.connections.attempts.get(
                data.get("id"),
                {
                    "status": "error",
                    "error": "This connection attempt has ended. Try again.",
                },
            )
        if operation == "connect_cancel":
            return await self.connections.cancel(data.get("id"))
        if operation == "disconnect":
            return await self.disconnect(data["path"], data["appId"])
        if operation == "build_feed":
            return self.feed.replay(data.get("sessionId"))
        if operation == "checkpoint":
            return await self.checkpoint(data.get("sessionId"))
        if operation == "checkpoint_reply":
            return await self.checkpoint_reply(data)
        from app.agent_app.framework_connections import is_connection

        remote = is_connection(data.get("path", ""))
        if remote and operation in {
            "manage",
            "maintenance",
            "sharing",
            "backup_delete",
            "workflow",
            "check",
            "lock_code",
            "update_adapter",
        }:
            raise ValueError(
                "This app runs elsewhere. Manage its files and process on its host."
            )

        if operation == "snapshot":
            return await self.snapshot()
        if operation == "task_status":
            return await self.bridge.request_status(data["path"], data["appId"])
        if operation == "maintenance":
            return await self.maintenance.info(data["path"], data["appId"])
        if operation == "sharing":
            path, app_id = data["path"], data["appId"]
            async with framework.lifecycle_lock(path):
                if data.get("action") == "info":
                    await self.known(path, app_id)
                    return self.sharing.links(path, app_id)
                await self.selected(path, app_id)
                if data.get("action") == "open":
                    result = await self.sharing.open(path, app_id, data["channel"])
                    await self.changed()
                    return result
                if data.get("action") == "close":
                    return await self.sharing.close(path, app_id, data["channel"])
                raise ValueError("Choose open or close sharing.")
        if operation == "backup_delete":
            return await self.maintenance.backup(
                data["path"], data["appId"], "delete", data.get("backupId")
            )
        if operation == "details":
            row = await self.known(data["path"], data["appId"])
            if row.get("connection"):
                return {"jobs": []}
            return {
                "jobs": await asyncio.to_thread(app_info.jobs, row["path"]),
                "codeLocked": await asyncio.to_thread(
                    app_info.code_locked, row["path"]
                ),
            }
        if operation == "info":
            return await app_info.info(self, data["path"], data["appId"])
        if operation == "live_info":
            return await app_info.live_info(self, data["path"], data["appId"])
        if operation == "commands":
            return await app_info.commands(self, data["path"], data["appId"])
        if operation == "check":
            return await app_info.check(self, data["path"], data["appId"])
        if operation == "lock_code":
            return await app_info.lock_code(
                self, data["path"], data["appId"], data.get("locked") is True
            )
        if operation == "update_adapter":
            return await app_info.update_adapter(self, data["path"], data["appId"])
        if operation == "conversation":
            # For a client that shows one chat beside an app.
            row = await self.known(data["path"], data["appId"])
            session = self.main_session(row)
            await self.changed()
            return {
                "path": data["path"],
                "appId": data["appId"],
                "sessionId": session.id,
            }
        if operation == "review_delivery":
            cli = await asyncio.to_thread(framework.configured_cli)
            receipt = self.store.get("delivery", data["key"])
            if (
                not receipt
                or receipt.get("home") != str(cli.home)
                or receipt.get("status") != "interrupted"
                or data.get("confirm") != receipt["taskId"]
            ):
                raise ValueError(
                    "Confirm an interrupted task in this profile before allowing another attempt."
                )
            receipt["retryApproved"] = True
            self.store.put("delivery", receipt["key"], receipt)
            return receipt
        if operation == "attach":
            return await self.attach(data["path"], data["appId"])
        if operation == "preference":
            if remote and any(
                name in data
                for name in (
                    "autoStart",
                    "logCleanup",
                    "backupsEnabled",
                    "backupInterval",
                    "backupKeep",
                )
            ):
                raise ValueError("Connected apps manage their own startup and backups.")
            attachment = await self.attach(data["path"], data["appId"])
            attachment = self.maintenance.patch(attachment, data)
            await self.changed()
            return attachment
        if operation == "workflow":
            return await self.workflow(
                data["activity"],
                data["request"],
                data.get("path"),
                data.get("appId"),
                creation=data.get("creation"),
            )
        if operation == "install":
            return await self.start_install(data["package"], data["requestId"])
        if operation in {"catalogue", "inspect"}:
            args = [operation]
            for key in ("search", "source", "from"):
                if data.get(key):
                    args.extend([f"--{key}", str(data[key])])
            if data.get("id"):
                if str(data["id"]).startswith("-"):
                    raise ValueError("Invalid catalogue ID.")
                args.append(str(data["id"]))
            return await command("agent-app", args)
        if operation == "manage":
            verb = data.get("verb")
            row = await self.selected(
                data["path"], data["appId"], allow_missing=verb == "forget"
            )
            if verb not in {
                "backup",
                "restore",
                "export",
                "remove",
                "forget",
                "validate",
                "owner",
                "invite",
            }:
                raise ValueError("Unsupported management command.")
            args = [data["path"], verb]
            if verb == "forget":
                if data.get("confirm") != data["appId"] or (
                    row["status"] != "missing" and data.get("keepFiles") is not True
                ):
                    raise ValueError(
                        "Confirm the current app and choose to keep its files before removing it from the list."
                    )
            if verb in {"backup", "restore"}:
                return await self.maintenance.backup(
                    data["path"], data["appId"], verb, data.get("backupId")
                )
            if verb == "remove" or (verb == "forget" and data.get("keepFiles") is True):
                if data.get("confirm") != data["appId"]:
                    raise ValueError("Confirm the selected app ID before removal.")
                if data.get("stopFirst") is True and row["status"] in {
                    "running",
                    "stopped",
                }:
                    # The sidebar confirmation covers stopping the live app.
                    # Upstream still owns removal and its data/archive guards.
                    stopped = await framework.change_app_state(
                        data["path"], data["appId"], "stop", reason=f"before {verb}"
                    )
                    await self.changed()
                    if stopped["status"] != "success":
                        raise RuntimeError(
                            stopped.get("message") or "The app could not be stopped."
                        )
                    await self.selected(data["path"], data["appId"])
                if verb == "remove":
                    await self.maintenance.before_remove(data["path"], data["appId"])
                    # A bare stop intentionally leaves the dev candidate alive.
                    # Deleting the app abandons that candidate too; its process
                    # otherwise holds the directory open on Windows.
                    stopped_dev = await command(
                        "agent-app", [data["path"], "stop", "--dev"]
                    )
                    if (
                        stopped_dev["status"] != "success"
                        or (stopped_dev.get("data") or {}).get("ok") is not True
                    ):
                        raise RuntimeError(
                            stopped_dev.get("stderr")
                            or stopped_dev.get("message")
                            or "The app's development instance could not be stopped."
                        )
                    await self.selected(data["path"], data["appId"])
                    args.append("--yes")
            if verb == "export":
                destination = (
                    self.store.path.parent / "exports" / f"{uuid.uuid4().hex}.zip"
                )
                destination.parent.mkdir(parents=True, exist_ok=True)
                args.extend(["--out", str(destination)])
            result = await command("agent-app", args)
            if (
                verb in {"remove", "forget"}
                and result["status"] == "success"
                and (result.get("data") or {}).get("ok") is True
            ):
                cli = await asyncio.to_thread(framework.configured_cli)
                key = app_key(cli.home, data["path"], data["appId"])
                attachment = self.store.get("attachment", key)
                if attachment:
                    # Keep the conversation, but never restart a deleted app
                    # or restore its old task permissions on a later launch.
                    attachment.update(
                        autoStart=False,
                        tasksAllowed=False,
                        ownerToolsAllowed=False,
                        backupsEnabled=False,
                    )
                    attachment.pop("startError", None)
                    attachment.pop("bridgeError", None)
                    attachment.pop("maintenanceResume", None)
                    self.store.put("attachment", key, attachment)
            await self.changed()
            return result
        if operation == "consent" and self.bridge:
            return await self.bridge.consent(
                data["path"],
                data["appId"],
                data.get("allow") is True,
                data.get("ownerTools") if "ownerTools" in data else None,
                data.get("revision"),
                data.get("reviewId"),
            )
        raise ValueError("Unknown framework request.")

    async def close(self):
        global _host
        if self.closing:
            return
        self.closing = True
        await self.maintenance.close()
        await self.sharing.shutdown()
        await self.views.close()
        if self.restoring:
            self.restoring.cancel()
            await asyncio.gather(self.restoring, return_exceptions=True)
        tasks = [*self.jobs.values(), *self.verification_runs.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.connections.close()
        if self.bridge:
            await self.bridge.close()
        if _host is self:
            _host = None
