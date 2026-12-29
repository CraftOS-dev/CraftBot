"""Asana client: tasks, projects, comments, files, status, portfolios, goals.

One account = one Asana user in one workspace. Callers name things the way
people do: a project by its name or link, a person by name, email or ``me``, a
task by its link, id or custom id (``ENG-12``). Texts are Markdown.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    FILE_TIMEOUT,
    ApiError,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    read_file,
    save_file,
    seg,
    within,
)
from ._rich import to_html

BASE = "https://app.asana.com/api/1.0"
_GID = re.compile(r"\d{5,}")
_CUSTOM_ID = re.compile(r"[a-z][a-z0-9]*-\d+", re.I)
_LINK_PART = {
    "task": re.compile(r"/task/(\d+)|/0/\d+/(\d+)"),
    "project": re.compile(r"/project/(\d+)|/0/(\d+)"),
    "portfolio": re.compile(r"/portfolio/(\d+)"),
    "goal": re.compile(r"/goals?/(\d+)"),
}
STATUSES = "on_track, at_risk, off_track, on_hold, complete"

TASK = (
    "name,completed,assignee.name,due_on,due_at,start_on,parent.name,permalink_url,"
    "memberships.project.name,memberships.section.name,tags.name,modified_at,"
    "custom_fields.name,custom_fields.display_value,num_subtasks,resource_subtype"
)
TASK_DETAIL = (
    f"{TASK},notes,created_at,created_by.name,completed_at,completed_by.name,"
    "followers.name,dependencies.name,dependents.name,approval_status,"
    "actual_time_minutes,start_at"
)
STORY = "text,created_at,created_by.name,resource_subtype,is_edited"
PROJECT = (
    "name,owner.name,team.name,due_on,start_on,archived,permalink_url,modified_at,"
    "current_status_update.status_type,current_status_update.title,privacy_setting"
)
FIELD = (
    "custom_field.name,custom_field.resource_subtype,custom_field.enum_options.name,"
    "custom_field.enum_options.enabled,custom_field.is_value_read_only"
)
UPDATE = "title,text,status_type,created_at,created_by.name"
PORTFOLIO = (
    "name,owner.name,due_on,start_on,permalink_url,current_status_update.status_type"
)
GOAL = (
    "name,owner.name,status,due_on,start_on,team.name,time_period.display_name,"
    "metric.current_display_value,metric.target_number_value,metric.unit"
)
ENTRY = (
    "duration_minutes,entered_on,description,created_by.name,task.name,billable_status"
)


@dataclass
class AsanaCredential(RestCredential):
    # The workspace every action works in unless it names another.
    workspace_id: str = ""
    workspace: str = ""


ASANA = IntegrationSpec(
    name="asana",
    platform_id="asana",
    cred_class=AsanaCredential,
    cred_file="asana.json",
)
SIGN_IN = SignIn(
    authorize_url="https://app.asana.com/-/oauth_authorize",
    token_url="https://app.asana.com/-/oauth_token",
    scopes=("default",),
    id_key="ASANA_SHARED_CLIENT_ID",
    secret_key="ASANA_SHARED_CLIENT_SECRET",
)


# ── values ──────────────────────────────────────────────────────────────


def nothing(value: Any) -> bool:
    return str(value).strip().lower() in {"none", "null", "nobody"}


def when(name: str, value: Any) -> Dict[str, Any]:
    """``due_on`` for a day, ``due_at`` for a time; "none" empties both."""
    given = str(value or "").strip()
    if not given:
        return {}
    if nothing(given):
        return {f"{name}_on": None}
    try:
        moment = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", given))
    except ValueError:
        raise ValueError(
            f"'{given}' is not a date. Use 2027-01-15 or 2027-01-15T14:00."
        ) from None
    if len(given) <= 10:
        return {f"{name}_on": given}
    return {f"{name}_at": moment.astimezone().isoformat(timespec="seconds")}


def named(value: Any) -> Any:
    return value.get("name") if isinstance(value, dict) else None


def lean_task(task: Dict[str, Any]) -> Dict[str, Any]:
    places = []
    for place in task.get("memberships") or []:
        project, section = named(place.get("project")), named(place.get("section"))
        if project:
            hide = not section or section in ("(no section)", "Untitled section")
            places.append(project if hide else f"{project} / {section}")
    kind = task.get("resource_subtype")
    return compact(
        {
            "id": task.get("gid"),
            "name": task.get("name"),
            "url": task.get("permalink_url"),
            "kind": None if kind == "default_task" else kind,
            "completed": task.get("completed"),
            "assignee": named(task.get("assignee")),
            "due": task.get("due_at") or task.get("due_on"),
            "start": task.get("start_at") or task.get("start_on"),
            "projects": places,
            "tags": [t.get("name") for t in task.get("tags") or []],
            "parent": named(task.get("parent")),
            "subtask_count": task.get("num_subtasks") or None,
            "fields": {
                f["name"]: f["display_value"]
                for f in task.get("custom_fields") or []
                if f.get("display_value")
            },
            "updated": task.get("modified_at"),
        }
    )


def lean_story(story: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "id": story.get("gid"),
            "text": story.get("text"),
            "by": named(story.get("created_by")),
            "at": story.get("created_at"),
        }
    )


def lean_project(project: Dict[str, Any]) -> Dict[str, Any]:
    status = project.get("current_status_update") or {}
    return compact(
        {
            "id": project.get("gid"),
            "name": project.get("name"),
            "url": project.get("permalink_url"),
            "owner": named(project.get("owner")),
            "team": named(project.get("team")),
            "start": project.get("start_on"),
            "due": project.get("due_on"),
            "status": status.get("status_type"),
            "archived": project.get("archived") or None,
            "privacy": project.get("privacy_setting"),
            "updated": project.get("modified_at"),
        }
    )


def lean_update(update: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "id": update.get("gid"),
            "title": update.get("title"),
            "status": update.get("status_type"),
            "text": update.get("text"),
            "by": named(update.get("created_by")),
            "at": update.get("created_at"),
        }
    )


def lean_goal(goal: Dict[str, Any]) -> Dict[str, Any]:
    metric = goal.get("metric") or {}
    return compact(
        {
            "id": goal.get("gid"),
            "name": goal.get("name"),
            "owner": named(goal.get("owner")),
            "status": goal.get("status"),
            "team": named(goal.get("team")),
            "period": (goal.get("time_period") or {}).get("display_name"),
            "due": goal.get("due_on"),
            "progress": metric.get("current_display_value"),
            "target": metric.get("target_number_value"),
            "unit": metric.get("unit"),
        }
    )


@register_client
class AsanaClient(RestClient):
    spec = ASANA
    PLATFORM_ID = ASANA.platform_id
    SERVICE = "Asana"
    BASE = BASE
    CREDENTIAL = AsanaCredential
    SIGN_IN = SIGN_IN
    LONGEST_PAUSE = 60.0  # the limit is per minute
    HINTS = {
        402: "This needs a paid Asana plan.",
        403: "The user has no permission for it.",
        404: "Check the id, and the workspace it is in.",
    }

    # ── transport ────────────────────────────────────────────────────

    def _get(self, path: str, fields: str = "", **params: Any) -> Any:
        """The ``data`` of one read."""
        query = {**params, "opt_fields": fields}
        return self._call("GET", path, params=query).get("data")

    def _page(self, path: str, fields: str, limit: int, page: Any, **params: Any):
        """One page of rows, and what gives the next one."""
        query = {**params, "opt_fields": fields, "limit": within(limit), "offset": page}
        body = self._call("GET", path, params=query)
        return body.get("data") or [], (body.get("next_page") or {}).get("offset")

    def _send(self, method: str, path: str, body: Any = None, fields: str = "") -> Any:
        """One change; Asana wraps both ways in ``data``."""
        sent = None if body is None else {"data": body}
        params = {"opt_fields": fields} if fields else None
        return self._call(method, path, params=params, json=sent).get("data")

    # ── workspaces, people, names ────────────────────────────────────

    def _workspace(self, workspace: Optional[str] = None) -> str:
        given = str(workspace or "").strip()
        home = self._load().workspace_id
        if not given and home:
            return home
        if _GID.fullmatch(given):
            return given
        rows = self._get("/workspaces", "name", limit=100) or []
        for row in rows:
            if not given or row["name"].lower() == given.lower():
                return row["gid"]
        known = ", ".join(r["name"] for r in rows)
        raise ValueError(f"There is no workspace '{given}'. There are: {known}.")

    def _find(self, kind: str, value: Any, space: str) -> str:
        """The id of a project, person, tag... from an id, link or name."""
        given = str(value or "").strip()
        if not given:
            raise ValueError(f"Say which {kind}: name, link or id.")
        if kind == "user" and (given.lower() == "me" or "@" in given):
            return given.lower()  # Asana takes these as they are
        if _GID.fullmatch(given):
            return given
        part = _LINK_PART.get(kind)
        link = part.search(given) if part and "://" in given else None
        if link:
            return next(g for g in link.groups() if g)
        rows = self._get(
            f"/workspaces/{space}/typeahead",
            "name,email" if kind == "user" else "name",
            resource_type=kind,
            query=given,
            count=20,
        )
        rows = rows or []
        exact = [r for r in rows if str(r.get("name")).lower() == given.lower()]
        fit = exact or rows
        if len(fit) == 1:
            return fit[0]["gid"]
        if not fit:
            raise ValueError(f"Asana finds no {kind} '{given}'.")
        seen = "; ".join(
            f"{r.get('name')} ({r.get('email') or r['gid']})" for r in fit[:10]
        )
        raise ValueError(f"Several match the {kind} '{given}': {seen}. Give its id.")

    def _people(self, people: Optional[Iterable[Any]], space: str) -> List[str]:
        return [self._find("user", p, space) for p in people or []]

    def _task(self, task: Any, space: str) -> str:
        """A task by id, link or custom id. Names are not unique."""
        given = str(task or "").strip()
        if _CUSTOM_ID.fullmatch(given):
            path = f"/workspaces/{space}/tasks/custom_id/{seg(given)}"
            return self._get(path)["gid"]
        if _GID.fullmatch(given) or "://" in given:
            return self._find("task", given, space)
        raise ValueError(
            f"'{given}' is no task id or link. Find the task with list_asana_tasks or "
            "search_asana_tasks."
        )

    def get_account(self) -> Result:
        me = self._get("/users/me", "name,email,workspaces.name")
        return ok(
            {
                "id": me.get("gid"),
                "name": me.get("name"),
                "email": me.get("email"),
                "current_workspace": self._workspace(),
                "workspaces": [
                    {"id": w["gid"], "name": w["name"]}
                    for w in me.get("workspaces") or []
                ],
            }
        )

    def list_teams(
        self,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        rows, more = self._page(
            f"/workspaces/{space}/teams", "name,description", limit, page
        )
        teams = [
            compact(
                {"id": t["gid"], "name": t["name"], "description": t.get("description")}
            )
            for t in rows
        ]
        return ok(clean({"teams": teams, "next": more}))

    def list_people(
        self,
        search: Optional[str] = None,
        team: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        if search and not team:
            rows = self._get(
                f"/workspaces/{space}/typeahead",
                "name,email",
                resource_type="user",
                query=search,
                count=50,
            )
        else:
            path = f"/workspaces/{space}/users"
            if team:
                path = f"/teams/{self._find('team', team, space)}/users"
            rows = self._get(path, "name,email")
        wanted = str(search or "").lower() if team else ""
        people = [
            compact({"id": u["gid"], "name": u.get("name"), "email": u.get("email")})
            for u in rows or []
            if wanted in f"{u.get('name')} {u.get('email')}".lower()
        ]
        return ok({"people": people})

    def list_notifications(
        self,
        unread_only: bool = True,
        limit: int = 30,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        rows, more = self._page(
            "/users/me/notifications",
            "created_at,created_by.name,is_read,story_resource_subtype,story,"
            "work_objects,work_objects.name",
            limit,
            page,
            workspace=self._workspace(workspace),
        )
        out = [
            compact(
                {
                    "id": n["gid"],
                    "at": n.get("created_at"),
                    "by": named(n.get("created_by")),
                    "type": n.get("story_resource_subtype"),
                    "about": [
                        {
                            "id": w.get("gid"),
                            "name": w.get("name"),
                            "kind": w.get("resource_type"),
                        }
                        for w in n.get("work_objects") or []
                    ],
                    "text": (n.get("story") or {}).get("text"),
                    "read": n.get("is_read") or None,
                }
            )
            for n in rows
            if not (unread_only and n.get("is_read"))
        ]
        return ok(clean({"notifications": out, "next": more}))

    def mark_notifications(
        self,
        notification_ids: List[str],
        read: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        action = "markRead" if read else "markUnread"
        self._send(
            "POST",
            f"/users/me/notifications/{action}",
            {
                "workspace": self._workspace(workspace),
                "notification_gids": [str(i) for i in notification_ids],
            },
        )
        return ok({"marked": len(notification_ids), "read": read})

    # ── tasks ────────────────────────────────────────────────────────

    def list_tasks(
        self,
        assignee: Optional[str] = None,
        project: Optional[str] = None,
        section: Optional[str] = None,
        tag: Optional[str] = None,
        include_completed: bool = False,
        updated_after: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """Tasks of one person, project, section or tag. Works on every plan."""
        space = self._workspace(workspace)
        done = None if include_completed else "now"  # "now": only open ones
        params: Dict[str, Any] = {"completed_since": done}
        if section and not project:
            raise ValueError("Give the project of the section too.")
        if tag and (project or assignee):
            raise ValueError("Give tag alone, or use search_asana_tasks.")
        path = "/tasks"
        if section:
            path = f"/sections/{self._section(section, project, space)}/tasks"
        elif project:
            path = f"/projects/{self._find('project', project, space)}/tasks"
        elif tag:
            path = f"/tags/{self._find('tag', tag, space)}/tasks"
            params = {}
        else:
            params["assignee"] = self._find("user", assignee or "me", space)
            params["workspace"] = space
            params["modified_since"] = updated_after
        rows, more = self._page(path, TASK, limit, page, **params)
        who = str(assignee or "").strip()
        if project and who:  # these lists have no filter for people
            person = self._get(f"/users/{seg(self._find('user', who, space))}", "name")
            rows = [
                r for r in rows if (r.get("assignee") or {}).get("gid") == person["gid"]
            ]
        if updated_after and "modified_since" not in params:
            rows = [r for r in rows if str(r.get("modified_at")) >= updated_after]
        if tag and not include_completed:
            rows = [r for r in rows if not r.get("completed")]
        return ok(clean({"tasks": [lean_task(t) for t in rows], "next": more}))

    def search_tasks(
        self,
        text: Optional[str] = None,
        assignee: Optional[str] = None,
        projects: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        completed: Optional[bool] = None,
        created_by: Optional[str] = None,
        due_before: Optional[str] = None,
        due_after: Optional[str] = None,
        updated_after: Optional[str] = None,
        blocked: Optional[bool] = None,
        sort_by: str = "modified_at",
        limit: int = 30,
        workspace: Optional[str] = None,
    ) -> Result:
        """Asana's search, for paid plans. It has no pages."""
        space = self._workspace(workspace)
        query: Dict[str, Any] = {
            "text": text,
            "completed": completed,
            "is_blocked": blocked,
            "due_on.before": due_before,
            "due_on.after": due_after,
            "sort_by": sort_by,
        }
        if assignee:
            query["assignee.any"] = self._find("user", assignee, space)
        if created_by:
            query["created_by.any"] = self._find("user", created_by, space)
        for key, kind, values in (
            ("projects.any", "project", projects),
            ("tags.any", "tag", tags),
        ):
            if values:
                query[key] = ",".join(self._find(kind, v, space) for v in values)
        if updated_after:
            timed = len(updated_after) > 10
            query["modified_at.after" if timed else "modified_on.after"] = updated_after
        rows = self._get(
            f"/workspaces/{space}/tasks/search", TASK, limit=within(limit), **query
        )
        return ok({"tasks": [lean_task(t) for t in rows or []]})

    def get_task(self, task: str, workspace: Optional[str] = None) -> Result:
        found = self._task(task, self._workspace(workspace))
        with ThreadPoolExecutor(max_workers=4) as pool:
            body = pool.submit(self._get, f"/tasks/{found}", TASK_DETAIL)
            subtasks = pool.submit(
                self._get, f"/tasks/{found}/subtasks", TASK, limit=100
            )
            stories = pool.submit(
                self._get, f"/tasks/{found}/stories", STORY, limit=100
            )
            files = pool.submit(
                self._get,
                "/attachments",
                "name,view_url,size,host",
                parent=found,
                limit=100,
            )
            task_, subs = body.result(), subtasks.result()
            talk, held = stories.result(), files.result()
        refs = lambda key: [  # noqa: E731
            {"id": t["gid"], "name": t.get("name")} for t in task_.get(key) or []
        ]
        more = {
            "description": task_.get("notes"),
            "created": task_.get("created_at"),
            "created_by": named(task_.get("created_by")),
            "completed_at": task_.get("completed_at"),
            "completed_by": named(task_.get("completed_by")),
            "approval": task_.get("approval_status"),
            "tracked_minutes": task_.get("actual_time_minutes"),
            "followers": [f.get("name") for f in task_.get("followers") or []],
            "waiting_on": refs("dependencies"),
            "blocking": refs("dependents"),
            "subtasks": [
                compact(
                    {
                        "id": s["gid"],
                        "name": s.get("name"),
                        "completed": s.get("completed"),
                        "assignee": named(s.get("assignee")),
                        "due": s.get("due_on"),
                    }
                )
                for s in subs or []
            ],
            "comments": [
                lean_story(s)
                for s in talk or []
                if s.get("resource_subtype") == "comment_added"
            ],
            "files": [
                {"id": a["gid"], "name": a.get("name"), "url": a.get("view_url")}
                for a in held or []
            ],
        }
        return ok({**lean_task(task_), **compact(more)})

    def _task_body(self, given: Dict[str, Any], space: str) -> Dict[str, Any]:
        """The fields that creating and updating share. "none" empties one."""
        body = clean({"name": given.get("name"), "completed": given.get("completed")})
        if given.get("description") is not None:
            body["html_notes"] = to_html(given["description"], headings=True)
        person = given.get("assignee")
        if person:
            body["assignee"] = (
                None if nothing(person) else self._find("user", person, space)
            )
        body.update(when("due", given.get("due")))
        body.update(when("start", given.get("start")))
        if given.get("kind"):
            kinds = {"task": "default_task"}
            body["resource_subtype"] = kinds.get(given["kind"], given["kind"])
        return body

    def create_task(
        self,
        name: str,
        project: Optional[str] = None,
        section: Optional[str] = None,
        description: Optional[str] = None,
        assignee: Optional[str] = None,
        due: Optional[str] = None,
        start: Optional[str] = None,
        parent: Optional[str] = None,
        followers: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        fields: Optional[Dict[str, Any]] = None,
        kind: str = "task",
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        space = self._workspace(workspace)
        if section and not project:
            raise ValueError("Give the project of the section too.")
        body = self._task_body(given, space)
        home = self._find("project", project, space) if project else ""
        place = self._section(section, home, space) if section else ""
        if home:
            body["projects"] = [home]
        elif not parent:
            body["workspace"] = space
            body.setdefault("assignee", "me")  # nobody would find it otherwise
        if parent:
            body["parent"] = self._task(parent, space)
        if followers:
            body["followers"] = self._people(followers, space)
        if tags:
            body["tags"] = [self._find("tag", t, space) for t in tags]
        if fields:
            if not home:
                raise ValueError("Custom fields belong to a project: give project.")
            known = self._project_fields(home)
            body["custom_fields"] = self._field_values(fields, known, space)
        made = self._send("POST", "/tasks", body, TASK)
        if place:
            self._send("POST", f"/sections/{place}/addTask", {"task": made["gid"]})
        return ok(lean_task(made))

    def update_task(
        self,
        task: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        completed: Optional[bool] = None,
        assignee: Optional[str] = None,
        due: Optional[str] = None,
        start: Optional[str] = None,
        parent: Optional[str] = None,
        fields: Optional[Dict[str, Any]] = None,
        approval: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        space = self._workspace(workspace)
        found = self._task(task, space)
        body = self._task_body(given, space)
        if approval:
            body["approval_status"] = approval
        if fields:
            known = self._get(
                f"/tasks/{found}", FIELD.replace("custom_field.", "custom_fields.")
            ).get("custom_fields")
            body["custom_fields"] = self._field_values(fields, known or [], space)
        above = None
        if parent and not nothing(parent):
            above = self._task(parent, space)
        if not body and not parent:
            raise ValueError("Give at least one thing to change.")
        if parent:
            self._send("POST", f"/tasks/{found}/setParent", {"parent": above})
        if body:
            return ok(lean_task(self._send("PUT", f"/tasks/{found}", body, TASK)))
        return ok(lean_task(self._get(f"/tasks/{found}", TASK)))

    def delete_task(self, task: str, workspace: Optional[str] = None) -> Result:
        found = self._task(task, self._workspace(workspace))
        self._send("DELETE", f"/tasks/{found}")
        return ok({"deleted": found, "note": "It stays in Asana's trash for 30 days."})

    def duplicate_task(
        self,
        task: str,
        name: Optional[str] = None,
        include: Optional[List[str]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found = self._task(task, self._workspace(workspace))
        parts = include or ["notes", "assignee", "subtasks", "projects", "tags"]
        name = name or f"Copy of {self._get(f'/tasks/{found}', 'name')['name']}"
        job = self._send(
            "POST",
            f"/tasks/{found}/duplicate",
            {"name": name, "include": ",".join(parts)},
            "new_task.name,status",
        )
        return ok({"id": (job.get("new_task") or {}).get("gid"), "name": name})

    def set_task_project(
        self,
        task: str,
        project: str,
        section: Optional[str] = None,
        included: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        """Put a task in a project or section, or take it out. A task may be
        in several projects."""
        space = self._workspace(workspace)
        found, home = self._task(task, space), self._find("project", project, space)
        body = {"project": home}
        if included and section:
            body["section"] = self._section(section, home, space)
        action = "addProject" if included else "removeProject"
        self._send("POST", f"/tasks/{found}/{action}", body)
        return ok({"task": found, "project": home, "included": included})

    def set_task_dependency(
        self,
        task: str,
        waits_on: List[str],
        related: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        found = self._task(task, space)
        others = [self._task(t, space) for t in waits_on]
        action = "addDependencies" if related else "removeDependencies"
        self._send("POST", f"/tasks/{found}/{action}", {"dependencies": others})
        return ok({"task": found, "waits_on": others, "related": related})

    def set_task_tag(
        self, task: str, tag: str, tagged: bool = True, workspace: Optional[str] = None
    ) -> Result:
        space = self._workspace(workspace)
        found, label = self._task(task, space), self._find("tag", tag, space)
        action = "addTag" if tagged else "removeTag"
        self._send("POST", f"/tasks/{found}/{action}", {"tag": label})
        return ok({"task": found, "tag": tag, "tagged": tagged})

    def set_task_followers(
        self,
        task: str,
        people: List[str],
        following: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        found = self._task(task, space)
        action = "addFollowers" if following else "removeFollowers"
        self._send(
            "POST",
            f"/tasks/{found}/{action}",
            {"followers": self._people(people, space)},
        )
        return ok({"task": found, "people": people, "following": following})

    # ── custom fields ────────────────────────────────────────────────

    def _project_fields(self, project_id: str) -> List[Dict[str, Any]]:
        rows = self._get(
            f"/projects/{project_id}/custom_field_settings", FIELD, limit=100
        )
        return [r["custom_field"] for r in rows or [] if r.get("custom_field")]

    def _field_values(
        self, wanted: Dict[str, Any], known: List[Dict[str, Any]], space: str
    ) -> Dict[str, Any]:
        """``{field id: stored value}`` for ``{field name: plain value}``."""
        out: Dict[str, Any] = {}
        for name, value in wanted.items():
            low = str(name).strip().lower()
            field = next(
                (f for f in known if low in (str(f.get("name")).lower(), f.get("gid"))),
                None,
            )
            if field is None:
                seen = ", ".join(str(f.get("name")) for f in known) or "none"
                raise ValueError(
                    f"There is no custom field '{name}'. There are: {seen}."
                )
            out[field["gid"]] = self._stored(field, value, space)
        return out

    def _stored(self, field: Dict[str, Any], value: Any, space: str) -> Any:
        kind = field.get("resource_subtype")
        rows = list(value) if isinstance(value, (list, tuple)) else [value]
        many = kind in ("multi_enum", "people", "reference")
        if value is None or (isinstance(value, str) and nothing(value)):
            return [] if many else None
        if kind in ("enum", "multi_enum"):
            known = {
                str(o.get("name")).lower(): o["gid"]
                for o in field.get("enum_options") or []
                if o.get("enabled") is not False
            }
            missing = [str(r) for r in rows if str(r).strip().lower() not in known]
            if missing:
                raise ValueError(
                    f"'{missing[0]}' is no option of {field.get('name')}. There are: "
                    f"{', '.join(known)}."
                )
            picked = [known[str(r).strip().lower()] for r in rows]
            return picked if kind == "multi_enum" else picked[0]
        if kind == "people":
            return self._people(rows, space)
        if kind == "date":
            found = when("x", value)
            return (
                {"date": found["x_on"]}
                if "x_on" in found
                else {"date_time": found["x_at"]}
            )
        return value

    # ── comments ─────────────────────────────────────────────────────

    def list_comments(
        self,
        task: str,
        include_changes: bool = False,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """Newest first; ``include_changes`` adds what else happened."""
        found = self._task(task, self._workspace(workspace))
        rows, more = self._page(
            f"/tasks/{found}/stories",
            STORY,
            limit,
            page,
            sort_ascending=False,
            resource_subtype=None if include_changes else "comment_added",
        )
        return ok(clean({"comments": [lean_story(s) for s in rows], "next": more}))

    def add_comment(
        self,
        task: str,
        text: str,
        mention: Optional[List[str]] = None,
        reply_to: Optional[str] = None,
        pinned: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        """``mention`` names people first in the comment, which notifies them."""
        space = self._workspace(workspace)
        found = self._task(task, space)
        lead = ""
        for person in mention or []:
            who = self._find("user", person, space)
            if not _GID.fullmatch(who):  # a mention needs the id itself
                who = self._get(f"/users/{seg(who)}", "name")["gid"]
            lead += f'<a data-asana-gid="{who}"/> '
        body = {
            "html_text": to_html(text, lead),
            "parent_comment": reply_to,
            "is_pinned": pinned or None,
        }
        made = self._send("POST", f"/tasks/{found}/stories", clean(body), STORY)
        return ok(lean_story(made))

    def update_comment(
        self, comment_id: str, text: Optional[str] = None, pinned: Optional[bool] = None
    ) -> Result:
        body = clean(
            {"html_text": to_html(text) if text else None, "is_pinned": pinned}
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        return ok(
            lean_story(self._send("PUT", f"/stories/{seg(comment_id)}", body, STORY))
        )

    def delete_comment(self, comment_id: str) -> Result:
        self._send("DELETE", f"/stories/{seg(comment_id)}")
        return ok({"deleted": comment_id})

    # ── files ────────────────────────────────────────────────────────

    def upload_file(
        self,
        file: str,
        task: Optional[str] = None,
        project: Optional[str] = None,
        name: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """A local file for a task, or for the key resources of a project."""
        if bool(task) == bool(project):
            raise ValueError("Give task or project.")
        space = self._workspace(workspace)
        parent = (
            self._task(task, space) if task else self._find("project", project, space)
        )
        called, data, kind = read_file(file)
        body = self._call(
            "POST",
            "/attachments",
            params={"opt_fields": "name,view_url"},
            data={"parent": parent},
            files={"file": (name or called, data, kind)},
            timeout=FILE_TIMEOUT,
        )["data"]
        return ok(
            {"id": body["gid"], "name": body.get("name"), "url": body.get("view_url")}
        )

    def attach_link(
        self,
        task: str,
        url: str,
        name: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        parent = self._task(task, self._workspace(workspace))
        fields = {
            "parent": parent,
            "resource_subtype": "external",
            "url": url,
            "name": name or url,
        }
        # A form of plain fields: Asana takes no other shape here.
        body = self._call(
            "POST",
            "/attachments",
            params={"opt_fields": "name,view_url"},
            files={k: (None, v) for k, v in fields.items()},
        )["data"]
        return ok({"id": body["gid"], "name": body.get("name")})

    def download_file(
        self, file_id: str, folder: str, name: Optional[str] = None
    ) -> Result:
        found = self._get(f"/attachments/{seg(file_id)}", "name,download_url,host")
        address = found.get("download_url")
        if not address:
            raise ValueError(f"This file is kept in {found.get('host')}, not in Asana.")
        # The address is signed: it must not get the token.
        response: httpx.Response = self._call(
            "GET", address, auth=False, raw=True, timeout=FILE_TIMEOUT
        )
        called = name or found.get("name") or Path(address.split("?")[0]).name
        return ok({"file": save_file(folder, called, response.content)})

    def delete_file(self, file_id: str) -> Result:
        self._send("DELETE", f"/attachments/{seg(file_id)}")
        return ok({"deleted": file_id})

    # ── projects and sections ────────────────────────────────────────

    def list_projects(
        self,
        search: Optional[str] = None,
        team: Optional[str] = None,
        archived: bool = False,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        if search:
            rows = self._get(
                f"/workspaces/{space}/typeahead",
                PROJECT,
                resource_type="project",
                query=search,
                count=within(limit),
            )
            return ok({"projects": [lean_project(p) for p in rows or []]})
        path = f"/workspaces/{space}/projects"
        if team:
            path = f"/teams/{self._find('team', team, space)}/projects"
        rows, more = self._page(path, PROJECT, limit, page, archived=archived)
        return ok(clean({"projects": [lean_project(p) for p in rows], "next": more}))

    def get_project(self, project: str, workspace: Optional[str] = None) -> Result:
        """The project with its sections, custom fields and task counts."""
        found = self._find("project", project, self._workspace(workspace))
        with ThreadPoolExecutor(max_workers=4) as pool:
            body = pool.submit(
                self._get, f"/projects/{found}", f"{PROJECT},notes,members.name"
            )
            sections = pool.submit(
                self._get, f"/projects/{found}/sections", "name", limit=100
            )
            counts = pool.submit(
                self._get,
                f"/projects/{found}/task_counts",
                "num_tasks,num_incomplete_tasks,num_completed_tasks",
            )
            fields = pool.submit(self._optional_fields, found)
            detail, parts = body.result(), sections.result()
            count, known = counts.result(), fields.result()
        more = {
            "description": detail.get("notes"),
            "members": [m.get("name") for m in detail.get("members") or []],
            "sections": [{"id": s["gid"], "name": s["name"]} for s in parts or []],
            "tasks_open": (count or {}).get("num_incomplete_tasks"),
            "tasks_done": (count or {}).get("num_completed_tasks"),
            "fields": [
                compact(
                    {
                        "name": f.get("name"),
                        "type": f.get("resource_subtype"),
                        "options": [
                            o.get("name")
                            for o in f.get("enum_options") or []
                            if o.get("enabled") is not False
                        ],
                        "read_only": f.get("is_value_read_only") or None,
                    }
                )
                for f in known
            ],
        }
        return ok({**lean_project(detail), **compact(more)})

    def _optional_fields(self, project_id: str) -> List[Dict[str, Any]]:
        """Custom fields, which free plans do not have."""
        try:
            return self._project_fields(project_id)
        except ApiError as e:
            if e.status in (402, 403):
                return []
            raise

    def _project_body(self, given: Dict[str, Any], space: str) -> Dict[str, Any]:
        body = clean(
            {
                "name": given.get("name"),
                "archived": given.get("archived"),
                "color": given.get("color"),
                "default_view": given.get("view"),
                "privacy_setting": given.get("privacy"),
            }
        )
        if given.get("description") is not None:
            body["html_notes"] = to_html(given["description"])
        owner = given.get("owner")
        if owner:
            body["owner"] = None if nothing(owner) else self._find("user", owner, space)
        for name in ("due", "start"):
            value = given.get(name)
            if value:
                body[f"{name}_on"] = None if nothing(value) else str(value)[:10]
        return body

    def create_project(
        self,
        name: str,
        team: Optional[str] = None,
        description: Optional[str] = None,
        view: str = "list",
        sections: Optional[List[str]] = None,
        owner: Optional[str] = None,
        start: Optional[str] = None,
        due: Optional[str] = None,
        color: Optional[str] = None,
        privacy: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        space = self._workspace(workspace)
        body = {**self._project_body(given, space), "workspace": space}
        if team:
            body["team"] = self._find("team", team, space)
        else:
            mine = self._get("/users/me/teams", "name", organization=space, limit=100)
            if mine and len(mine) == 1:
                body["team"] = mine[0]["gid"]
            elif mine:
                seen = ", ".join(t["name"] for t in mine)
                raise ValueError(f"Say which team. The user is in: {seen}.")
        made = self._send("POST", "/projects", body, PROJECT)
        for section in sections or []:
            self._send("POST", f"/projects/{made['gid']}/sections", {"name": section})
        return ok(lean_project(made))

    def update_project(
        self,
        project: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        owner: Optional[str] = None,
        start: Optional[str] = None,
        due: Optional[str] = None,
        color: Optional[str] = None,
        privacy: Optional[str] = None,
        archived: Optional[bool] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        space = self._workspace(workspace)
        body = self._project_body(given, space)
        if not body:
            raise ValueError("Give at least one thing to change.")
        found = self._find("project", project, space)
        return ok(lean_project(self._send("PUT", f"/projects/{found}", body, PROJECT)))

    def delete_project(self, project: str, workspace: Optional[str] = None) -> Result:
        found = self._find("project", project, self._workspace(workspace))
        self._send("DELETE", f"/projects/{found}")
        return ok({"deleted": found})

    def duplicate_project(
        self,
        project: str,
        name: str,
        include: Optional[List[str]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found = self._find("project", project, self._workspace(workspace))
        parts = include or ["notes", "task_notes", "task_subtasks", "task_dates"]
        body = {"name": name, "include": ",".join(parts)}
        job = self._send(
            "POST", f"/projects/{found}/duplicate", body, "new_project.name,status"
        )
        return ok(
            {
                "id": (job.get("new_project") or {}).get("gid"),
                "name": name,
                "note": "Asana still copies the tasks.",
            }
        )

    def set_project_members(
        self,
        project: str,
        people: List[str],
        included: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        found = self._find("project", project, space)
        action = "addMembers" if included else "removeMembers"
        self._send(
            "POST",
            f"/projects/{found}/{action}",
            {"members": ",".join(self._people(people, space))},
        )
        return ok({"project": found, "people": people, "included": included})

    def list_templates(
        self,
        kind: str = "project",
        project: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """Project templates of the workspace, or task templates of a project."""
        space = self._workspace(workspace)
        if kind == "task":
            if not project:
                raise ValueError("Task templates belong to a project: give project.")
            rows, _more = self._page(
                "/task_templates",
                "name",
                100,
                None,
                project=self._find("project", project, space),
            )
        elif kind == "project":
            rows, _more = self._page(
                "/project_templates", "name,team.name", 100, None, workspace=space
            )
        else:
            raise ValueError("kind is project or task.")
        return ok(
            {
                "templates": [
                    compact(
                        {
                            "id": t["gid"],
                            "name": t.get("name"),
                            "team": named(t.get("team")),
                        }
                    )
                    for t in rows
                ]
            }
        )

    def create_from_template(
        self,
        template_id: str,
        name: str,
        kind: str = "project",
        team: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        if kind == "task":
            path = f"/task_templates/{seg(template_id)}/instantiateTask"
            job = self._send("POST", path, {"name": name}, "new_task.name")
            made = job.get("new_task") or {}
        elif kind == "project":
            home = (
                self._find("team", team, self._workspace(workspace)) if team else None
            )
            path = f"/project_templates/{seg(template_id)}/instantiateProject"
            body = clean({"name": name, "team": home})
            made = self._send("POST", path, body, "new_project.name").get("new_project")
            made = made or {}
        else:
            raise ValueError("kind is project or task.")
        return ok({"id": made.get("gid"), "name": name})

    def _section(self, section: str, project: Optional[str], space: str) -> str:
        """A section by name or id, inside its project."""
        given = str(section).strip()
        if _GID.fullmatch(given):
            return given
        home = self._find("project", project, space)
        rows = self._get(f"/projects/{home}/sections", "name", limit=100) or []
        for row in rows:
            if row["name"].lower() == given.lower():
                return row["gid"]
        seen = ", ".join(r["name"] for r in rows)
        raise ValueError(f"The project has no section '{given}'. There are: {seen}.")

    def create_section(
        self,
        project: str,
        name: str,
        before: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        home = self._find("project", project, space)
        ahead = self._section(before, home, space) if before else None
        made = self._send(
            "POST",
            f"/projects/{home}/sections",
            clean({"name": name, "insert_before": ahead}),
        )
        return ok({"id": made["gid"], "name": made.get("name")})

    def update_section(
        self,
        project: str,
        section: str,
        name: Optional[str] = None,
        before: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """Rename a section, or move it in front of another one."""
        if not name and not before:
            raise ValueError("Give name or before.")
        space = self._workspace(workspace)
        home = self._find("project", project, space)
        found = self._section(section, home, space)
        if before:
            ahead = self._section(before, home, space)
            body = {"section": found, "before_section": ahead}
            self._send("POST", f"/projects/{home}/sections/insert", body)
        if name:
            self._send("PUT", f"/sections/{found}", {"name": name})
        return ok({"id": found, "name": name or section})

    def delete_section(
        self, project: str, section: str, workspace: Optional[str] = None
    ) -> Result:
        space = self._workspace(workspace)
        found = self._section(section, self._find("project", project, space), space)
        self._send("DELETE", f"/sections/{found}")
        return ok({"deleted": found})

    # ── status updates ───────────────────────────────────────────────

    def _subject(
        self,
        project: Optional[str],
        portfolio: Optional[str],
        goal: Optional[str],
        space: str,
    ) -> str:
        given = [
            (k, v)
            for k, v in (("project", project), ("portfolio", portfolio), ("goal", goal))
            if v
        ]
        if len(given) != 1:
            raise ValueError("Give one of project, portfolio or goal.")
        return self._find(given[0][0], given[0][1], space)

    def list_status_updates(
        self,
        project: Optional[str] = None,
        portfolio: Optional[str] = None,
        goal: Optional[str] = None,
        limit: int = 10,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        parent = self._subject(project, portfolio, goal, self._workspace(workspace))
        rows, more = self._page("/status_updates", UPDATE, limit, page, parent=parent)
        return ok(clean({"updates": [lean_update(u) for u in rows], "next": more}))

    def post_status_update(
        self,
        title: str,
        text: str,
        status: str,
        project: Optional[str] = None,
        portfolio: Optional[str] = None,
        goal: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        parent = self._subject(project, portfolio, goal, self._workspace(workspace))
        made = self._send(
            "POST",
            "/status_updates",
            {
                "parent": parent,
                "title": title,
                "text": text,
                "html_text": to_html(text),
                "status_type": status,
            },
            UPDATE,
        )
        return ok(lean_update(made))

    def delete_status_update(self, update_id: str) -> Result:
        self._send("DELETE", f"/status_updates/{seg(update_id)}")
        return ok({"deleted": update_id})

    # ── portfolios ───────────────────────────────────────────────────

    @staticmethod
    def _lean_portfolio(row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": row.get("gid"),
                "name": row.get("name"),
                "url": row.get("permalink_url"),
                "owner": named(row.get("owner")),
                "start": row.get("start_on"),
                "due": row.get("due_on"),
                "status": (row.get("current_status_update") or {}).get("status_type"),
            }
        )

    def list_portfolios(
        self,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """The user's own portfolios: Asana lists no others."""
        rows, more = self._page(
            "/portfolios",
            PORTFOLIO,
            limit,
            page,
            workspace=self._workspace(workspace),
            owner="me",
        )
        found = [self._lean_portfolio(p) for p in rows]
        return ok(clean({"portfolios": found, "next": more}))

    def get_portfolio(
        self,
        portfolio: str,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found = self._find("portfolio", portfolio, self._workspace(workspace))
        body = self._get(f"/portfolios/{found}", PORTFOLIO)
        rows, more = self._page(f"/portfolios/{found}/items", PROJECT, limit, page)
        items = [lean_project(p) for p in rows]
        return ok(clean({**self._lean_portfolio(body), "items": items, "next": more}))

    def create_portfolio(
        self,
        name: str,
        projects: Optional[List[str]] = None,
        color: str = "light-blue",
        public: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        items = [self._find("project", p, space) for p in projects or []]
        body = {"name": name, "color": color, "public": public, "workspace": space}
        made = self._send("POST", "/portfolios", body, PORTFOLIO)
        for item in items:
            self._send("POST", f"/portfolios/{made['gid']}/addItem", {"item": item})
        return ok(self._lean_portfolio(made))

    def update_portfolio(
        self,
        portfolio: str,
        name: Optional[str] = None,
        color: Optional[str] = None,
        start: Optional[str] = None,
        due: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        body = clean({"name": name, "color": color, "start_on": start, "due_on": due})
        if not body:
            raise ValueError("Give at least one thing to change.")
        found = self._find("portfolio", portfolio, self._workspace(workspace))
        done = self._send("PUT", f"/portfolios/{found}", body, PORTFOLIO)
        return ok(self._lean_portfolio(done))

    def delete_portfolio(
        self, portfolio: str, workspace: Optional[str] = None
    ) -> Result:
        found = self._find("portfolio", portfolio, self._workspace(workspace))
        self._send("DELETE", f"/portfolios/{found}")
        return ok({"deleted": found, "note": "Its projects stay."})

    def set_portfolio_project(
        self,
        portfolio: str,
        project: str,
        included: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        found = self._find("portfolio", portfolio, space)
        item = self._find("project", project, space)
        action = "addItem" if included else "removeItem"
        self._send("POST", f"/portfolios/{found}/{action}", {"item": item})
        return ok({"portfolio": found, "project": item, "included": included})

    # ── goals ────────────────────────────────────────────────────────

    def list_goals(
        self,
        team: Optional[str] = None,
        company_only: bool = False,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        params: Dict[str, Any] = {"workspace": None if team else space}
        if team:
            params["team"] = self._find("team", team, space)
        elif company_only:
            params["is_workspace_level"] = True
        rows, more = self._page("/goals", GOAL, limit, page, **params)
        return ok(clean({"goals": [lean_goal(g) for g in rows], "next": more}))

    def get_goal(self, goal: str, workspace: Optional[str] = None) -> Result:
        found = self._find("goal", goal, self._workspace(workspace))
        body = self._get(f"/goals/{found}", f"{GOAL},notes,followers.name")
        links = self._get(
            "/goal_relationships",
            "supporting_resource.name,supporting_resource.resource_type",
            supported_goal=found,
            limit=100,
        )
        more = {
            "description": body.get("notes"),
            "followers": [f.get("name") for f in body.get("followers") or []],
            "supported_by": [
                {
                    "id": r["supporting_resource"].get("gid"),
                    "name": r["supporting_resource"].get("name"),
                    "kind": r["supporting_resource"].get("resource_type"),
                }
                for r in links or []
                if r.get("supporting_resource")
            ],
        }
        return ok({**lean_goal(body), **compact(more)})

    def _period(self, period: Optional[str], day: Optional[str], space: str) -> str:
        """A time period by its name, such as "Q1 FY27". Asana wants one for
        every goal: without a name it is the shortest around ``day``."""
        if period and _GID.fullmatch(period):
            return period
        rows, _more = self._page(
            "/time_periods", "display_name,start_on,end_on", 100, None, workspace=space
        )
        if period:
            low = period.strip().lower()
            fit = [r for r in rows if str(r.get("display_name")).lower() == low]
        else:
            day = day or datetime.now().strftime("%Y-%m-%d")
            fit = [
                r
                for r in rows
                if str(r.get("start_on")) <= day <= str(r.get("end_on") or "")
            ]
            fit.sort(key=lambda r: r["start_on"], reverse=True)
        if fit:
            return fit[0]["gid"]
        seen = ", ".join(str(r.get("display_name")) for r in rows[:30])
        raise ValueError(f"There is no period '{period or day}'. There are: {seen}.")

    def create_goal(
        self,
        name: str,
        period: Optional[str] = None,
        due: Optional[str] = None,
        description: Optional[str] = None,
        team: Optional[str] = None,
        owner: str = "me",
        target: Optional[float] = None,
        start_value: float = 0,
        unit: str = "none",
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        body = clean(
            {
                "name": name,
                "workspace": space,
                "owner": self._find("user", owner, space),
                "team": self._find("team", team, space) if team else None,
                "is_workspace_level": not team,
                "time_period": self._period(period, due, space),
                "due_on": due,
                "html_notes": to_html(description) if description else None,
            }
        )
        made = self._send("POST", "/goals", body, GOAL)
        if target is not None:
            metric = {
                "precision": 0 if float(target).is_integer() else 2,
                "unit": unit,
                "initial_number_value": start_value,
                "current_number_value": start_value,
                "target_number_value": target,
                "progress_source": "manual",
            }
            path = f"/goals/{made['gid']}/setMetric"
            made = self._send("POST", path, metric, GOAL)
        return ok(lean_goal(made))

    def update_goal(
        self,
        goal: str,
        name: Optional[str] = None,
        status: Optional[str] = None,
        progress: Optional[float] = None,
        due: Optional[str] = None,
        owner: Optional[str] = None,
        description: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """``progress`` is the current value of the goal's measure."""
        space = self._workspace(workspace)
        body = clean(
            {
                "name": name,
                "status": status,
                "due_on": due,
                "owner": self._find("user", owner, space) if owner else None,
                "html_notes": to_html(description) if description else None,
            }
        )
        if not body and progress is None:
            raise ValueError("Give at least one thing to change.")
        found = self._find("goal", goal, space)
        done: Dict[str, Any] = {}
        if body:
            done = self._send("PUT", f"/goals/{found}", body, GOAL)
        if progress is not None:
            path = f"/goals/{found}/setMetricCurrentValue"
            done = self._send("POST", path, {"current_number_value": progress}, GOAL)
        return ok(lean_goal(done))

    def delete_goal(self, goal: str, workspace: Optional[str] = None) -> Result:
        found = self._find("goal", goal, self._workspace(workspace))
        self._send("DELETE", f"/goals/{found}")
        return ok({"deleted": found})

    # ── time tracking ────────────────────────────────────────────────

    @staticmethod
    def _lean_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": entry.get("gid"),
                "minutes": entry.get("duration_minutes"),
                "day": entry.get("entered_on"),
                "task": named(entry.get("task")),
                "by": named(entry.get("created_by")),
                "description": entry.get("description"),
                "billable": entry.get("billable_status") == "billable" or None,
            }
        )

    def list_time(
        self,
        task: Optional[str] = None,
        project: Optional[str] = None,
        person: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        limit: int = 100,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        params = clean(
            {
                "task": self._task(task, space) if task else None,
                "attributable_to": self._find("project", project, space)
                if project
                else None,
                "user": self._find("user", person or "me", space)
                if person or not (task or project)
                else None,
                "workspace": space,
                "entered_on_start_date": start,
                "entered_on_end_date": end,
            }
        )
        rows, more = self._page("/time_tracking_entries", ENTRY, limit, page, **params)
        entries = [self._lean_entry(e) for e in rows]
        total = sum(e.get("minutes") or 0 for e in entries)
        return ok(clean({"entries": entries, "total_minutes": total, "next": more}))

    def add_time(
        self,
        task: str,
        minutes: int,
        day: Optional[str] = None,
        description: Optional[str] = None,
        billable: Optional[bool] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found = self._task(task, self._workspace(workspace))
        kind = {True: "billable", False: "nonBillable", None: None}[billable]
        body = clean(
            {
                "duration_minutes": int(minutes),
                "entered_on": day or datetime.now().strftime("%Y-%m-%d"),
                "description": description,
                "billable_status": kind,
            }
        )
        made = self._send("POST", f"/tasks/{found}/time_tracking_entries", body, ENTRY)
        return ok(self._lean_entry(made))

    def update_time(
        self,
        entry_id: str,
        minutes: Optional[int] = None,
        day: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Result:
        body = clean(
            {"duration_minutes": minutes, "entered_on": day, "description": description}
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        path = f"/time_tracking_entries/{seg(entry_id)}"
        return ok(self._lean_entry(self._send("PUT", path, body, ENTRY)))

    def delete_time(self, entry_id: str) -> Result:
        self._send("DELETE", f"/time_tracking_entries/{seg(entry_id)}")
        return ok({"deleted": entry_id})

    # ── tags ─────────────────────────────────────────────────────────

    def list_tags(
        self,
        search: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        space = self._workspace(workspace)
        if search:
            rows = self._get(
                f"/workspaces/{space}/typeahead",
                "name,color",
                resource_type="tag",
                query=search,
                count=within(limit),
            )
            more = None
        else:
            rows, more = self._page("/tags", "name,color", limit, page, workspace=space)
        tags = [
            compact({"id": t["gid"], "name": t.get("name"), "color": t.get("color")})
            for t in rows or []
        ]
        return ok(clean({"tags": tags, "next": more}))

    def create_tag(
        self,
        name: str,
        color: Optional[str] = None,
        notes: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        body = clean(
            {
                "name": name,
                "color": color,
                "notes": notes,
                "workspace": self._workspace(workspace),
            }
        )
        made = self._send("POST", "/tags", body)
        return ok({"id": made["gid"], "name": made.get("name")})

    def update_tag(
        self,
        tag: str,
        name: Optional[str] = None,
        color: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        body = clean({"name": name, "color": color})
        if not body:
            raise ValueError("Give at least one thing to change.")
        found = self._find("tag", tag, self._workspace(workspace))
        done = self._send("PUT", f"/tags/{found}", body, "name,color")
        return ok({"id": found, "name": done.get("name"), "color": done.get("color")})

    def delete_tag(self, tag: str, workspace: Optional[str] = None) -> Result:
        found = self._find("tag", tag, self._workspace(workspace))
        self._send("DELETE", f"/tags/{found}")
        return ok({"deleted": tag})
