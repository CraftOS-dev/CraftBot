"""ClickUp client: tasks, comments, checklists, structure, time, docs, chat, goals.

One account = one ClickUp user in one Workspace. Callers name things the way
people do: a List by its name or link, a person by name, email or ``me``, a
task by id, custom id or link, dates as ``2027-01-15``. The client turns them
into ClickUp's ids and milliseconds, and its answers back.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from ...oauth_flow import OAuthFlow
from .._rest import (
    FILE_TIMEOUT,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    read_file,
    seg,
    text,
    within,
)

BASE = "https://api.clickup.com/api"
PRIORITIES = {"urgent": 1, "high": 2, "normal": 3, "low": 4}
# Error codes of a sign-in that is dead. ClickUp also answers 401 when the
# user has no access to one thing.
_DEAD = {"OAUTH_017", "OAUTH_019", "OAUTH_021", "OAUTH_025", "OAUTH_077"}
_TREE_SECONDS = 300.0
_CUSTOM_ID = re.compile(r"[a-z][a-z0-9_]*-\d+", re.I)
_TASK_LINK = re.compile(r"/t/(?:\d+/)?([a-z0-9_-]+)", re.I)
_PLACE_LINK = re.compile(r"/(?:v/)?(li|l/li|f|o/f|s|o/s)/(\d+)")
_DOC_LINK = re.compile(r"/v/dc/([a-z0-9-]+)(?:/([a-z0-9-]+))?", re.I)
_TASK_PAGES = 10


@dataclass
class ClickUpCredential(RestCredential):
    # The Workspace every action works in unless it names another.
    workspace_id: str = ""
    workspace: str = ""


CLICKUP = IntegrationSpec(
    name="clickup",
    platform_id="clickup",
    cred_class=ClickUpCredential,
    cred_file="clickup.json",
)


class ClickUpSignIn(SignIn):
    """ClickUp describes its token request as JSON, not as a form."""

    def flow(self, client_id: str = "") -> OAuthFlow:
        flow = super().flow(client_id)
        flow.token_request_json = True
        return flow


SIGN_IN = ClickUpSignIn(
    authorize_url="https://app.clickup.com/api",
    token_url=f"{BASE}/v2/oauth/token",
    id_key="CLICKUP_SHARED_CLIENT_ID",
    secret_key="CLICKUP_SHARED_CLIENT_SECRET",
    pkce=False,  # the app's secret takes its place
    has_chooser=True,  # the page asks which Workspaces to open
)


# ── values ──────────────────────────────────────────────────────────────


def nothing(value: Any) -> bool:
    return str(value).strip().lower() in {"none", "null", "nobody"}


def to_ms(value: Any) -> Tuple[int, bool]:
    """Milliseconds, and whether a time was given. ClickUp keeps a day
    without a time as 4 in the morning."""
    given = str(value).strip()
    if given.isdigit() and len(given) >= 12:
        return int(given), True
    try:
        moment = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", given))
    except ValueError:
        raise ValueError(
            f"'{given}' is not a date. Use 2027-01-15 or 2027-01-15T14:00."
        ) from None
    timed = len(given) > 10
    if not timed:
        moment = moment.replace(hour=4)
    return int(moment.astimezone().timestamp() * 1000), timed


def from_ms(value: Any) -> Optional[str]:
    """A date, with its time unless that is ClickUp's 4 in the morning."""
    try:
        moment = datetime.fromtimestamp(int(value) / 1000).astimezone()
    except (TypeError, ValueError, OSError, OverflowError):
        return None
    if (moment.hour, moment.minute, moment.second) == (4, 0, 0):
        return moment.strftime("%Y-%m-%d")
    return moment.isoformat(timespec="minutes")


def minutes_of(ms: Any) -> Optional[int]:
    try:
        return round(int(ms) / 60000)
    except (TypeError, ValueError):
        return None


def priority_of(value: Any) -> Optional[int]:
    given = str(value).strip().lower()
    if given in PRIORITIES:
        return PRIORITIES[given]
    if given in {"1", "2", "3", "4"}:
        return int(given)
    raise ValueError("priority is urgent, high, normal, low or none.")


def priority_name(value: Any) -> Optional[str]:
    """The name in ClickUp's priority object, or behind its bare number."""
    if isinstance(value, dict):
        return value.get("priority")
    return next((name for name, n in PRIORITIES.items() if n == value), None)


def names(people: Any) -> List[str]:
    return [p.get("username") or p.get("email") for p in people or [] if p]


def field_value(field: Dict[str, Any]) -> Any:
    """What a custom field shows, from what ClickUp stores."""
    value, kind = field.get("value"), field.get("type")
    options = (field.get("type_config") or {}).get("options") or []
    if value is None or value == "":
        return None
    if kind == "drop_down":  # the option's position, or its id
        for option in options:
            if value in (option.get("orderindex"), option.get("id")):
                return option.get("name")
    if kind == "labels":
        known = {o.get("id"): o.get("label") for o in options}
        return [known.get(v, v) for v in value]
    if kind == "date":
        return from_ms(value)
    if kind == "users" and isinstance(value, list):
        return names(value)
    if kind == "tasks" and isinstance(value, list):
        return [t.get("name") or t.get("id") for t in value]
    if kind == "location" and isinstance(value, dict):
        return value.get("formatted_address")
    if kind in ("automatic_progress", "manual_progress") and isinstance(value, dict):
        return value.get("percent_completed", value.get("current"))
    return value


def lean_task(task: Dict[str, Any]) -> Dict[str, Any]:
    custom = task.get("custom_fields") or []
    fields = {
        f.get("name"): shown
        for f in (custom if isinstance(custom, list) else [custom])
        if (shown := field_value(f)) not in (None, [], "")
    }
    folder = task.get("folder") or {}
    return compact(
        {
            "id": task.get("custom_id") or task.get("id"),
            "name": task.get("name"),
            "url": task.get("url"),
            "status": (task.get("status") or {}).get("status"),
            "priority": priority_name(task.get("priority")),
            "assignees": names(task.get("assignees")),
            "due": from_ms(task.get("due_date")),
            "start": from_ms(task.get("start_date")),
            "tags": [t.get("name") for t in task.get("tags") or []],
            "list": (task.get("list") or {}).get("name"),
            "folder": None if folder.get("hidden") else folder.get("name"),
            "parent": task.get("parent"),
            "points": task.get("points"),
            "estimate_minutes": minutes_of(task.get("time_estimate")),
            "tracked_minutes": minutes_of(task.get("time_spent")),
            "fields": fields,
            "updated": from_ms(task.get("date_updated")),
            "closed": from_ms(task.get("date_closed")),
        }
    )


def lean_comment(comment: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "id": comment.get("id"),
            "text": (comment.get("comment_text") or "").strip(),
            "by": (comment.get("user") or {}).get("username"),
            "at": from_ms(comment.get("date")),
            "assigned_to": (comment.get("assignee") or {}).get("username"),
            "resolved": comment.get("resolved") or None,
            "replies": comment.get("reply_count") or None,
        }
    )


def lean_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    task = entry.get("task")
    task = task if isinstance(task, dict) else {}
    running = str(entry.get("duration") or "").startswith("-")
    return compact(
        {
            "id": entry.get("id"),
            "task": task.get("name"),
            "task_id": task.get("custom_id") or task.get("id"),
            "by": (entry.get("user") or {}).get("username"),
            "minutes": None if running else minutes_of(entry.get("duration")),
            "running": running or None,
            "start": from_ms(entry.get("start")),
            "end": from_ms(entry.get("end")),
            "description": entry.get("description"),
            "billable": entry.get("billable") or None,
            "tags": [t.get("name") for t in entry.get("tags") or []],
        }
    )


@register_client
class ClickUpClient(RestClient):
    spec = CLICKUP
    PLATFORM_ID = CLICKUP.platform_id
    SERVICE = "ClickUp"
    BASE = BASE
    CREDENTIAL = ClickUpCredential
    SIGN_IN = SIGN_IN
    LONGEST_PAUSE = 61.0  # the limit is per minute
    HINTS = {404: "Check the id, and the Workspace it is in."}

    def __init__(self) -> None:
        super().__init__()
        self._trees: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._teams: Tuple[float, List[Dict[str, Any]]] = (0.0, [])

    # ── transport ────────────────────────────────────────────────────

    def _auth(self, token: str) -> Dict[str, str]:
        """A personal token goes as it is; a sign-in token as Bearer."""
        oauth = self._load().kind == "oauth"
        return {"Authorization": f"Bearer {token}" if oauth else token}

    def _message(self, body: Any) -> str:
        if isinstance(body, dict) and isinstance(body.get("err"), str):
            return body["err"]
        return super()._message(body)

    def _problem(self, response: httpx.Response, body: Any) -> str:
        code = body.get("ECODE") if isinstance(body, dict) else None
        if response.status_code == 401 and code and code not in _DEAD:
            return (
                f"{self._message(body)}. The user has no access to it, or the id is "
                "wrong."
            )
        return super()._problem(response, body)

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        reset = response.headers.get("x-ratelimit-reset") or ""
        if reset.isdigit():
            return max(int(reset) - time.time(), 1.0)
        return super()._pause(response, attempt)

    # ── Workspaces and people ────────────────────────────────────────

    def _workspaces(self) -> List[Dict[str, Any]]:
        read, teams = self._teams
        if not teams or time.monotonic() - read > _TREE_SECONDS:
            teams = self._call("GET", "/v2/team").get("teams") or []
            self._teams = (time.monotonic(), teams)
        return teams

    def _workspace(self, workspace: Optional[str] = None) -> str:
        given = str(workspace or "").strip()
        if not given:
            home = self._load().workspace_id
            if home:
                return home
            teams = self._workspaces()
            if not teams:
                raise ValueError("This ClickUp user is in no Workspace.")
            return str(teams[0]["id"])
        teams = self._workspaces()
        for team in teams:
            if given.lower() in (str(team["id"]), str(team.get("name")).lower()):
                return str(team["id"])
        known = ", ".join(str(t.get("name")) for t in teams)
        raise ValueError(f"There is no Workspace '{given}'. There are: {known}.")

    def _members(self, team: str) -> List[Dict[str, Any]]:
        found = next((t for t in self._workspaces() if str(t["id"]) == team), {})
        return [m["user"] for m in found.get("members") or [] if m.get("user")]

    def _person(self, person: Any, team: str) -> int:
        given = str(person).strip()
        if given.isdigit():
            return int(given)
        me = self._load().user_id
        if given.lower() == "me" and me:
            return int(me)
        low, people = given.lower(), self._members(team)
        exact = [
            p
            for p in people
            if low in (str(p.get(k) or "").lower() for k in ("email", "username"))
        ]
        fit = exact or [
            p for p in people if low in str(p.get("username") or "").lower()
        ]
        if len(fit) == 1:
            return int(fit[0]["id"])
        seen = ", ".join(
            f"{p.get('username')} ({p.get('email')})" for p in (fit or people)[:20]
        )
        why = "Several people match" if fit else "Nobody is called"
        raise ValueError(f"{why} '{given}'. There are: {seen}.")

    def _people(self, people: Optional[Iterable[Any]], team: str) -> List[int]:
        return [self._person(p, team) for p in people or []]

    def get_account(self) -> Result:
        me = self._call("GET", "/v2/user").get("user") or {}
        spaces = [
            {
                "id": str(t.get("id")),
                "name": t.get("name"),
                "members": len(t.get("members") or []),
            }
            for t in self._workspaces()
        ]
        return ok(
            compact(
                {
                    "id": str(me.get("id") or ""),
                    "name": me.get("username"),
                    "email": me.get("email"),
                    "current_workspace": self._workspace(),
                    "workspaces": spaces,
                }
            )
        )

    def list_members(self, workspace: Optional[str] = None) -> Result:
        people = self._members(self._workspace(workspace))
        return ok(
            {
                "members": [
                    compact(
                        {
                            "id": p.get("id"),
                            "name": p.get("username"),
                            "email": p.get("email"),
                        }
                    )
                    for p in people
                ]
            }
        )

    def list_templates(
        self, kind: str = "task", workspace: Optional[str] = None
    ) -> Result:
        paths = {
            "task": "taskTemplate",
            "list": "list_template",
            "folder": "folder_template",
        }
        if kind not in paths:
            raise ValueError("kind is task, list or folder.")
        team = self._workspace(workspace)
        body = self._call(
            "GET",
            f"/v2/team/{team}/{paths[kind]}",
            params={"page": 0} if kind == "task" else None,
        )
        rows = body.get("templates") or []
        return ok({"templates": [{"id": r["id"], "name": r["name"]} for r in rows]})

    # ── structure: Spaces, Folders, Lists ────────────────────────────

    def _tree(self, team: str, fresh: bool = False) -> List[Dict[str, Any]]:
        """Every Space with its Folders and Lists, kept for a few minutes."""
        read, tree = self._trees.get(team, (0.0, []))
        if tree and not fresh and time.monotonic() - read < _TREE_SECONDS:
            return tree
        spaces = self._call("GET", f"/v2/team/{team}/space").get("spaces") or []

        def fill(space: Dict[str, Any]) -> Dict[str, Any]:
            folders = self._call("GET", f"/v2/space/{space['id']}/folder")
            lists = self._call("GET", f"/v2/space/{space['id']}/list")
            row = lambda r: {"id": str(r["id"]), "name": r.get("name")}  # noqa: E731
            return {
                **row(space),
                "private": space.get("private") or None,
                "folders": [
                    {**row(f), "lists": [row(x) for x in f.get("lists") or []]}
                    for f in folders.get("folders") or []
                ],
                "lists": [row(x) for x in lists.get("lists") or []],
            }

        with ThreadPoolExecutor(max_workers=4) as pool:
            tree = list(pool.map(fill, spaces))
        self._trees[team] = (time.monotonic(), tree)
        return tree

    @staticmethod
    def _walk(tree: List[Dict[str, Any]]) -> Iterable[Tuple[str, Dict[str, Any], str]]:
        """(kind, row, where it is) of everything in the tree."""
        for space in tree:
            yield "space", space, space["name"]
            for folder in space["folders"]:
                yield "folder", folder, f"{space['name']} / {folder['name']}"
                for row in folder["lists"]:
                    path = f"{space['name']} / {folder['name']} / {row['name']}"
                    yield "list", row, path
            for row in space["lists"]:
                yield "list", row, f"{space['name']} / {row['name']}"

    def _find(self, kind: str, value: Any, team: str) -> str:
        """The id of a Space, Folder or List from an id, link or name. A path
        such as "Marketing / Blog" tells equal names apart."""
        given = str(value or "").strip()
        if not given:
            raise ValueError(f"Say which {kind.title()}: name, link or id.")
        link = _PLACE_LINK.search(given) if "://" in given else None
        if link:
            return link[2]
        if given.isdigit():
            return given
        low = re.sub(r"\s*/\s*", " / ", given.lower())
        for fresh in (False, True):  # it may be newer than the kept tree
            rows = [
                (row["id"], path)
                for what, row, path in self._walk(self._tree(team, fresh))
                if what == kind
            ]
            exact = [r for r in rows if r[1].lower().split(" / ")[-1] == low]
            fit = exact or [r for r in rows if r[1].lower().endswith(low)]
            fit = fit or [r for r in rows if low in r[1].lower()]
            if fit:
                break
        if len(fit) == 1:
            return fit[0][0]
        seen = "; ".join(f"{path} (id {i})" for i, path in (fit or rows)[:20])
        why = "Several match" if fit else f"There is no {kind.title()}"
        raise ValueError(f"{why} '{given}'. There are: {seen or 'none'}.")

    def get_structure(
        self, space: Optional[str] = None, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        tree = self._tree(team, fresh=True)
        if space:
            found = self._find("space", space, team)
            tree = [s for s in tree if s["id"] == found]
        return ok({"spaces": compact(tree)})

    def get_list(self, list: str, workspace: Optional[str] = None) -> Result:
        found = self._find("list", list, self._workspace(workspace))
        body = self._call("GET", f"/v2/list/{found}")
        fields = self._call("GET", f"/v2/list/{found}/field").get("fields") or []
        return ok(
            compact(
                {
                    "id": body.get("id"),
                    "name": body.get("name"),
                    "space": (body.get("space") or {}).get("name"),
                    "folder": (body.get("folder") or {}).get("name"),
                    "description": body.get("content"),
                    "tasks": body.get("task_count"),
                    "due": from_ms(body.get("due_date")),
                    "statuses": [
                        {"name": s.get("status"), "type": s.get("type")}
                        for s in body.get("statuses") or []
                    ],
                    "fields": [self._lean_field(f) for f in fields],
                }
            )
        )

    @staticmethod
    def _lean_field(field: Dict[str, Any]) -> Dict[str, Any]:
        options = (field.get("type_config") or {}).get("options") or []
        return compact(
            {
                "name": field.get("name"),
                "type": field.get("type"),
                "options": [o.get("name") or o.get("label") for o in options],
                "required": field.get("required") or None,
            }
        )

    def create_space(
        self, name: str, private: bool = False, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        on = {"enabled": True}
        days = {
            "start_date": True,
            "remap_due_dates": True,
            "remap_closed_due_date": False,
        }
        features = {
            "due_dates": {**on, **days},
            **{
                k: on
                for k in (
                    "time_tracking",
                    "tags",
                    "time_estimates",
                    "checklists",
                    "custom_fields",
                    "remap_dependencies",
                    "dependency_warning",
                    "portfolios",
                )
            },
        }
        made = self._call(
            "POST",
            f"/v2/team/{team}/space",
            json={"name": name, "multiple_assignees": True, "features": features},
        )
        if private:
            self._call("PUT", f"/v2/space/{made['id']}", json={"private": True})
        self._trees.pop(team, None)
        return ok({"id": made["id"], "name": made.get("name")})

    def create_folder(
        self,
        name: str,
        space: str,
        parent_folder: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        inside = self._find("folder", parent_folder, team) if parent_folder else None
        made = self._call(
            "POST",
            f"/v2/space/{self._find('space', space, team)}/folder",
            json=clean({"name": name, "parent_folder_id": inside}),
        )
        self._trees.pop(team, None)
        return ok({"id": made["id"], "name": made.get("name")})

    def create_list(
        self,
        name: str,
        space: Optional[str] = None,
        folder: Optional[str] = None,
        description: Optional[str] = None,
        due_date: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        if bool(space) == bool(folder):
            raise ValueError("Give the space or the folder to create the List in.")
        team = self._workspace(workspace)
        kind = "folder" if folder else "space"
        body: Dict[str, Any] = {"name": name, "markdown_content": description}
        if due_date:
            body["due_date"], body["due_date_time"] = to_ms(due_date)
        made = self._call(
            "POST",
            f"/v2/{kind}/{self._find(kind, folder or space, team)}/list",
            json=clean(body),
        )
        self._trees.pop(team, None)
        return ok({"id": made["id"], "name": made.get("name")})

    def rename_place(
        self,
        kind: str,
        place: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """A new name for a Space, Folder or List; a List also has a text."""
        kind = self._kind(kind)
        if description and kind != "list":
            raise ValueError("Only a List has a description.")
        if not name and not description:
            raise ValueError("Give at least one thing to change.")
        team = self._workspace(workspace)
        found = self._find(kind, place, team)
        body = {"name": name, "markdown_content": description}
        if not name:  # ClickUp wants the name every time
            body["name"] = self._call("GET", f"/v2/list/{found}").get("name")
        self._call("PUT", f"/v2/{kind}/{found}", json=clean(body))
        self._trees.pop(team, None)
        return ok({"id": found, "name": body["name"]})

    @staticmethod
    def _kind(kind: str) -> str:
        low = str(kind).strip().lower()
        if low not in ("space", "folder", "list"):
            raise ValueError("kind is space, folder or list.")
        return low

    def delete_place(
        self, kind: str, place: str, workspace: Optional[str] = None
    ) -> Result:
        kind, team = self._kind(kind), self._workspace(workspace)
        found = self._find(kind, place, team)
        self._call("DELETE", f"/v2/{kind}/{found}")
        self._trees.pop(team, None)
        return ok({"deleted": found, "kind": kind})

    # ── tasks ────────────────────────────────────────────────────────

    def _task(self, task: Any, team: str) -> Tuple[str, Dict[str, Any]]:
        """The path part of a task, and the query a custom id needs."""
        given = str(task or "").strip()
        link = _TASK_LINK.search(given) if "://" in given else None
        found = link[1] if link else given.lstrip("#")
        if not found:
            raise ValueError("Say which task: its id or link.")
        if _CUSTOM_ID.fullmatch(found):
            return seg(found), {"custom_task_ids": "true", "team_id": team}
        return seg(found), {}

    def _task_id(self, task: Any, team: str) -> str:
        """ClickUp's own id, for the calls that take no custom id."""
        found, query = self._task(task, team)
        if not query:
            return found
        return self._call("GET", f"/v2/task/{found}", params=query)["id"]

    def list_tasks(
        self,
        assignee: Optional[str] = None,
        list: Optional[str] = None,
        folder: Optional[str] = None,
        space: Optional[str] = None,
        statuses: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        words: Optional[str] = None,
        due_before: Optional[str] = None,
        due_after: Optional[str] = None,
        updated_after: Optional[str] = None,
        include_closed: bool = False,
        subtasks: bool = True,
        order_by: str = "updated",
        limit: int = 30,
        page: int = 0,
        workspace: Optional[str] = None,
    ) -> Result:
        """Tasks of a Workspace, 100 to a page. ClickUp cannot search names,
        so ``words`` reads up to ten pages and keeps what fits."""
        team = self._workspace(workspace)
        query: Dict[str, Any] = {
            "order_by": order_by,
            "include_closed": include_closed,
            "subtasks": subtasks,
        }
        for key, value, kind in (
            ("list_ids[]", list, "list"),
            ("project_ids[]", folder, "folder"),
            ("space_ids[]", space, "space"),
        ):
            if value:
                query[key] = [self._find(kind, value, team)]
        if assignee:
            query["assignees[]"] = [self._person(assignee, team)]
        if statuses:
            query["statuses[]"] = [str(s).lower() for s in statuses]
        if tags:
            query["tags[]"] = [str(t).lower() for t in tags]
        for key, value in (
            ("due_date_lt", due_before),
            ("due_date_gt", due_after),
            ("date_updated_gt", updated_after),
        ):
            if value:
                query[key] = to_ms(value)[0]
        if due_before and len(due_before) <= 10:  # the whole day
            query["due_date_lt"] += int(timedelta(hours=20).total_seconds() * 1000)
        size, wanted = within(limit), str(words or "").lower().split()
        found: List[Dict[str, Any]] = []
        more = False
        for step in range(_TASK_PAGES if wanted else 1):
            rows = (
                self._call(
                    "GET",
                    f"/v2/team/{team}/task",
                    params={**query, "page": page + step},
                ).get("tasks")
                or []
            )
            found += [
                r
                for r in rows
                if all(w in str(r.get("name") or "").lower() for w in wanted)
            ]
            more = len(rows) >= 100
            if not more or len(found) >= size:
                break
        out: Dict[str, Any] = {"tasks": [lean_task(t) for t in found[:size]]}
        if len(found) > size:
            out["more"] = f"{len(found) - size} more fit. Use limit 100 or filters."
        elif more:
            out["next_page"] = page + step + 1
        return ok(out)

    def get_task(self, task: str, workspace: Optional[str] = None) -> Result:
        team = self._workspace(workspace)
        found, query = self._task(task, team)
        body = self._call(
            "GET",
            f"/v2/task/{found}",
            params={
                **query,
                "include_subtasks": True,
                "include_markdown_description": True,
            },
        )
        waits = [
            d
            for d in body.get("dependencies") or []
            if d.get("task_id") == body.get("id")
        ]
        blocks = [
            d
            for d in body.get("dependencies") or []
            if d.get("depends_on") == body.get("id")
        ]
        more = {
            "description": body.get("markdown_description")
            or body.get("description")
            or body.get("text_content"),
            "creator": (body.get("creator") or {}).get("username"),
            "created": from_ms(body.get("date_created")),
            "watchers": names(body.get("watchers")),
            "subtasks": [
                {
                    "id": s.get("custom_id") or s.get("id"),
                    "name": s.get("name"),
                    "status": (s.get("status") or {}).get("status"),
                }
                for s in body.get("subtasks") or []
            ],
            "checklists": [
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "items": [
                        {
                            "id": i.get("id"),
                            "name": i.get("name"),
                            "done": bool(i.get("resolved")),
                        }
                        for i in c.get("items") or []
                    ],
                }
                for c in body.get("checklists") or []
            ],
            "waiting_on": [d.get("depends_on") for d in waits],
            "blocking": [d.get("task_id") for d in blocks],
            "linked": [
                t.get("link_id") if t.get("task_id") == body.get("id") else t["task_id"]
                for t in body.get("linked_tasks") or []
            ],
            "attachments": [
                {"id": a.get("id"), "name": a.get("title"), "url": a.get("url")}
                for a in body.get("attachments") or []
            ],
        }
        return ok({**lean_task(body), **compact(more)})

    def _task_body(self, given: Dict[str, Any], team: str) -> Dict[str, Any]:
        """The fields that creating and updating share. "none" empties one."""
        body = clean(
            {
                "name": given.get("name"),
                "markdown_content": given.get("description"),
                "status": given.get("status"),
                "points": given.get("points"),
            }
        )
        priority = given.get("priority")
        if priority:
            body["priority"] = None if nothing(priority) else priority_of(priority)
        for name in ("due_date", "start_date"):
            value = given.get(name)
            if value and nothing(value):
                body[name] = None
            elif value:
                body[name], body[f"{name}_time"] = to_ms(value)
        if given.get("estimate_minutes") is not None:
            body["time_estimate"] = int(given["estimate_minutes"]) * 60000
        if given.get("parent"):
            body["parent"] = self._task_id(given["parent"], team)
        return body

    def create_task(
        self,
        name: str,
        list: str,
        description: Optional[str] = None,
        assignees: Optional[List[str]] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        due_date: Optional[str] = None,
        start_date: Optional[str] = None,
        tags: Optional[List[str]] = None,
        parent: Optional[str] = None,
        estimate_minutes: Optional[int] = None,
        points: Optional[float] = None,
        fields: Optional[Dict[str, Any]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        team = self._workspace(workspace)
        home = self._find("list", list, team)
        body = clean(self._task_body(given, team))
        if assignees:
            body["assignees"] = self._people(assignees, team)
        if tags:
            body["tags"] = tags
        if fields:
            body["custom_fields"] = [
                {"id": i, **self._sent_field(value)}
                for i, value in self._field_values(fields, home, team)
            ]
        made = self._call("POST", f"/v2/list/{home}/task", json=body)
        return ok(lean_task(made))

    def create_task_from_template(
        self, name: str, list: str, template_id: str, workspace: Optional[str] = None
    ) -> Result:
        home = self._find("list", list, self._workspace(workspace))
        made = self._call(
            "POST",
            f"/v2/list/{home}/taskTemplate/{seg(template_id)}",
            json={"name": name},
        )
        task = made.get("task") or {}
        return ok(compact({"id": made.get("id") or task.get("id"), "name": name}))

    def update_task(
        self,
        task: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        due_date: Optional[str] = None,
        start_date: Optional[str] = None,
        add_assignees: Optional[List[str]] = None,
        remove_assignees: Optional[List[str]] = None,
        add_watchers: Optional[List[str]] = None,
        remove_watchers: Optional[List[str]] = None,
        parent: Optional[str] = None,
        estimate_minutes: Optional[int] = None,
        points: Optional[float] = None,
        archived: Optional[bool] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        team = self._workspace(workspace)
        found, query = self._task(task, team)
        body = self._task_body(given, team)
        for key, add, remove in (
            ("assignees", add_assignees, remove_assignees),
            ("watchers", add_watchers, remove_watchers),
        ):
            if add or remove:
                body[key] = {
                    "add": self._people(add, team),
                    "rem": self._people(remove, team),
                }
        if archived is not None:
            body["archived"] = archived
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._call("PUT", f"/v2/task/{found}", params=query, json=body)
        return ok(lean_task(done))

    def delete_task(self, task: str, workspace: Optional[str] = None) -> Result:
        found, query = self._task(task, self._workspace(workspace))
        self._call("DELETE", f"/v2/task/{found}", params=query)
        return ok(
            {"deleted": found, "note": "It stays in ClickUp's trash for 30 days."}
        )

    def move_task(
        self, task: str, list: str, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        home, moved = self._find("list", list, team), self._task_id(task, team)
        self._call(
            "PUT",
            f"/v3/workspaces/{team}/tasks/{moved}/home_list/{home}",
            json={"move_custom_fields": True},
        )
        return ok({"task": moved, "list_id": home})

    def set_task_in_list(
        self,
        task: str,
        list: str,
        included: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        """Show a task in one more List, or no longer."""
        team = self._workspace(workspace)
        other, shown = self._find("list", list, team), self._task_id(task, team)
        self._call("POST" if included else "DELETE", f"/v2/list/{other}/task/{shown}")
        return ok({"task": shown, "list_id": other, "included": included})

    def merge_tasks(
        self, into: str, tasks: List[str], workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        target = self._task_id(into, team)
        sources = [self._task_id(t, team) for t in tasks]
        if not sources or target in sources:
            raise ValueError(
                "Name the tasks to merge, other than the one they go into."
            )
        self._call(
            "POST", f"/v2/task/{target}/merge", json={"source_task_ids": sources}
        )
        return ok({"task": target, "merged": sources})

    def set_task_tag(
        self, task: str, tag: str, tagged: bool = True, workspace: Optional[str] = None
    ) -> Result:
        found, query = self._task(task, self._workspace(workspace))
        self._call(
            "POST" if tagged else "DELETE",
            f"/v2/task/{found}/tag/{seg(tag.lower())}",
            params=query,
        )
        return ok({"task": found, "tag": tag, "tagged": tagged})

    def set_task_relation(
        self,
        task: str,
        other_task: str,
        relation: str = "linked",
        related: bool = True,
        workspace: Optional[str] = None,
    ) -> Result:
        """``waiting_on`` and ``blocking`` are dependencies, ``linked`` is not."""
        team = self._workspace(workspace)
        found, other = self._task_id(task, team), self._task_id(other_task, team)
        method = "POST" if related else "DELETE"
        if relation == "linked":
            self._call(method, f"/v2/task/{found}/link/{other}")
        elif relation in ("waiting_on", "blocking"):
            key = "depends_on" if relation == "waiting_on" else "dependency_of"
            path = f"/v2/task/{found}/dependency"
            if related:
                self._call(method, path, json={key: other})
            else:
                self._call(method, path, params={key: other})
        else:
            raise ValueError("relation is waiting_on, blocking or linked.")
        return ok({"task": found, relation: other, "related": related})

    def get_time_in_status(self, task: str, workspace: Optional[str] = None) -> Result:
        found, query = self._task(task, self._workspace(workspace))
        body = self._call("GET", f"/v2/task/{found}/time_in_status", params=query)
        rows = [body.get("current_status") or {}, *(body.get("status_history") or [])]
        return ok(
            {
                "statuses": [
                    compact(
                        {
                            "status": r.get("status"),
                            "minutes": (r.get("total_time") or {}).get("by_minute"),
                            "since": from_ms((r.get("total_time") or {}).get("since")),
                            "current": n == 0 or None,
                        }
                    )
                    for n, r in enumerate(rows)
                    if r
                ]
            }
        )

    def attach_file(
        self,
        task: str,
        file: str,
        name: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found, query = self._task(task, self._workspace(workspace))
        called, data, kind = read_file(file, most_mb=1000)
        body = self._call(
            "POST",
            f"/v2/task/{found}/attachment",
            params=query,
            files={"attachment": (name or called, data, kind)},
            timeout=FILE_TIMEOUT,
        )
        return ok(
            compact(
                {
                    "id": body.get("id"),
                    "name": body.get("title"),
                    "url": body.get("url"),
                }
            )
        )

    # ── custom fields ────────────────────────────────────────────────

    @staticmethod
    def _sent_field(value: Any) -> Dict[str, Any]:
        """The body of one field value. A date carries whether it has a time."""
        if isinstance(value, tuple):
            return {"value": value[0], "value_options": {"time": value[1]}}
        return {"value": value}

    def _field_values(
        self, wanted: Dict[str, Any], list_id: str, team: str
    ) -> List[Tuple[str, Any]]:
        """Ids and stored values for ``{field name: plain value}``."""
        known = self._call("GET", f"/v2/list/{list_id}/field").get("fields") or []
        out = []
        for name, value in wanted.items():
            low = str(name).strip().lower()
            field = next(
                (
                    f
                    for f in known
                    if low in (str(f.get("name")).lower(), str(f.get("id")).lower())
                ),
                None,
            )
            if field is None:
                seen = ", ".join(str(f.get("name")) for f in known)
                raise ValueError(
                    f"The List has no field '{name}'. There are: {seen or 'none'}."
                )
            out.append((field["id"], self._stored(field, value, team)))
        return out

    def _stored(self, field: Dict[str, Any], value: Any, team: str) -> Any:
        kind, name = field.get("type"), field.get("name")
        options = (field.get("type_config") or {}).get("options") or []
        if isinstance(value, dict):
            return value  # already in ClickUp's own shape
        if kind in ("drop_down", "labels"):
            said = {
                str(o.get("name") or o.get("label")).lower(): o.get("id")
                for o in options
            }
            picked = []
            for one in value if isinstance(value, (list, tuple)) else [value]:
                found = said.get(str(one).strip().lower())
                if not found:
                    raise ValueError(
                        f"'{one}' is no option of {name}. There are: {', '.join(said)}."
                    )
                picked.append(found)
            return picked if kind == "labels" else picked[0]
        if kind == "date":
            return to_ms(value)
        if kind == "users":
            people = value if isinstance(value, (list, tuple)) else [value]
            return {"add": self._people(people, team), "rem": []}
        if kind == "tasks":
            rows = value if isinstance(value, (list, tuple)) else [value]
            return {"add": [self._task_id(t, team) for t in rows], "rem": []}
        if kind == "manual_progress":
            return {"current": value}
        return value

    def set_task_fields(
        self, task: str, fields: Dict[str, Any], workspace: Optional[str] = None
    ) -> Result:
        """Custom fields by name. ``None`` or "none" empties a field."""
        if not fields:
            raise ValueError("Give at least one field.")
        team = self._workspace(workspace)
        found, query = self._task(task, team)
        body = self._call("GET", f"/v2/task/{found}", params=query)
        home = str((body.get("list") or {}).get("id") or "")
        own = body["id"]
        full = {k: v for k, v in fields.items() if v is not None and not nothing(v)}
        empty = {k: "x" for k in fields if k not in full}
        stored = self._field_values(full, home, team) if full else []
        cleared = []
        if empty:
            known = {
                str(f.get("name")).lower(): f["id"]
                for f in body.get("custom_fields") or []
            }
            for name in empty:
                if str(name).lower() not in known:
                    raise ValueError(f"The task has no field '{name}'.")
                cleared.append(known[str(name).lower()])
        for i, value in stored:
            self._call(
                "POST", f"/v2/task/{own}/field/{i}", json=self._sent_field(value)
            )
        for i in cleared:
            self._call("DELETE", f"/v2/task/{own}/field/{i}")
        return ok({"task": own, "set": [*full], "cleared": [*empty]})

    # ── views ────────────────────────────────────────────────────────

    def list_views(
        self,
        list: Optional[str] = None,
        folder: Optional[str] = None,
        space: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        path = f"/v2/team/{team}/view"
        for kind, value in (("list", list), ("folder", folder), ("space", space)):
            if value:
                path = f"/v2/{kind}/{self._find(kind, value, team)}/view"
                break
        body = self._call("GET", path)
        rows = [*(body.get("views") or [])]
        rows += [v for v in (body.get("required_views") or {}).values() if v]
        return ok(
            {
                "views": [
                    {"id": v.get("id"), "name": v.get("name"), "type": v.get("type")}
                    for v in rows
                ]
            }
        )

    def get_view_tasks(self, view_id: str, page: int = 0) -> Result:
        body = self._call("GET", f"/v2/view/{seg(view_id)}/task", params={"page": page})
        out: Dict[str, Any] = {"tasks": [lean_task(t) for t in body.get("tasks") or []]}
        if body.get("last_page") is False:
            out["next_page"] = page + 1
        return ok(out)

    # ── comments ─────────────────────────────────────────────────────

    def _comment_path(
        self, task: Optional[str], list: Optional[str], team: str
    ) -> Tuple[str, Dict[str, Any]]:
        if bool(task) == bool(list):
            raise ValueError("Give task or list.")
        if task:
            found, query = self._task(task, team)
            return f"/v2/task/{found}/comment", query
        return f"/v2/list/{self._find('list', list, team)}/comment", {}

    def list_comments(
        self,
        task: Optional[str] = None,
        list: Optional[str] = None,
        comment_id: Optional[str] = None,
        before: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """25 to a page, newest first. ``before`` is ``next`` of the page
        before; with ``comment_id`` the replies of that comment."""
        if comment_id:
            body = self._call("GET", f"/v2/comment/{seg(comment_id)}/reply")
            return ok(
                {"comments": [lean_comment(c) for c in body.get("comments") or []]}
            )
        path, query = self._comment_path(task, list, self._workspace(workspace))
        if before:
            start, _sep, start_id = before.partition(":")
            query = {**query, "start": start, "start_id": start_id}
        rows = self._call("GET", path, params=query).get("comments") or []
        out: Dict[str, Any] = {"comments": [lean_comment(c) for c in rows]}
        if len(rows) >= 25:
            out["next"] = f"{rows[-1].get('date')}:{rows[-1].get('id')}"
        return ok(out)

    def add_comment(
        self,
        text: str,
        task: Optional[str] = None,
        list: Optional[str] = None,
        reply_to: Optional[str] = None,
        assignee: Optional[str] = None,
        notify_all: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        query: Dict[str, Any] = {}
        if reply_to:
            path = f"/v2/comment/{seg(reply_to)}/reply"
        else:
            path, query = self._comment_path(task, list, team)
        # Comments on a List are plain text.
        plain = bool(list) and not reply_to
        body = {
            "comment_text" if plain else "comment_markdown": text,
            "notify_all": notify_all,
            "assignee": self._person(assignee, team) if assignee else None,
        }
        done = self._call("POST", path, params=query, json=clean(body))
        return ok({"id": str(done.get("id") or ""), "at": from_ms(done.get("date"))})

    def update_comment(
        self,
        comment_id: str,
        text: Optional[str] = None,
        resolved: Optional[bool] = None,
        assignee: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace) if assignee else ""
        body = clean(
            {
                "comment_text": text,
                "resolved": resolved,
                "assignee": self._person(assignee, team) if assignee else None,
            }
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        self._call("PUT", f"/v2/comment/{seg(comment_id)}", json=body)
        return ok({"id": comment_id, "changed": [*body]})

    def delete_comment(self, comment_id: str) -> Result:
        self._call("DELETE", f"/v2/comment/{seg(comment_id)}")
        return ok({"deleted": comment_id})

    # ── checklists ───────────────────────────────────────────────────

    def add_checklist(
        self,
        task: str,
        name: str = "Checklist",
        items: Optional[List[str]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        found, query = self._task(task, self._workspace(workspace))
        made = self._call(
            "POST", f"/v2/task/{found}/checklist", params=query, json={"name": name}
        )["checklist"]
        if items:
            return self.add_checklist_items(made["id"], items)
        return ok({"checklist_id": made["id"], "name": name})

    def add_checklist_items(self, checklist_id: str, items: List[str]) -> Result:
        found: Dict[str, Any] = {}
        for item in items:
            found = (
                self._call(
                    "POST",
                    f"/v2/checklist/{seg(checklist_id)}/checklist_item",
                    json={"name": item},
                ).get("checklist")
                or {}
            )
        rows = [
            {"id": i.get("id"), "name": i.get("name"), "done": bool(i.get("resolved"))}
            for i in found.get("items") or []
        ]
        return ok({"checklist_id": checklist_id, "items": rows})

    def update_checklist_item(
        self,
        checklist_id: str,
        item_id: str,
        done: Optional[bool] = None,
        name: Optional[str] = None,
        assignee: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        who = None
        if assignee:
            who = str(self._person(assignee, self._workspace(workspace)))
        body = clean({"resolved": done, "name": name, "assignee": who})
        if not body:
            raise ValueError("Give at least one thing to change.")
        self._call(
            "PUT",
            f"/v2/checklist/{seg(checklist_id)}/checklist_item/{seg(item_id)}",
            json=body,
        )
        return ok({"item_id": item_id, "changed": [*body]})

    def delete_checklist(
        self, checklist_id: str, item_id: Optional[str] = None
    ) -> Result:
        path = f"/v2/checklist/{seg(checklist_id)}"
        path += f"/checklist_item/{seg(item_id)}" if item_id else ""
        self._call("DELETE", path)
        return ok({"deleted": item_id or checklist_id})

    # ── tags ─────────────────────────────────────────────────────────

    def _tags(self, space_id: str) -> List[Dict[str, Any]]:
        return self._call("GET", f"/v2/space/{space_id}/tag").get("tags") or []

    def list_tags(self, space: str, workspace: Optional[str] = None) -> Result:
        found = self._find("space", space, self._workspace(workspace))
        rows = [
            {"name": t["name"], "color": t.get("tag_bg")} for t in self._tags(found)
        ]
        return ok({"tags": rows})

    def create_tag(
        self,
        space: str,
        name: str,
        color: str = "#5C7CFA",
        workspace: Optional[str] = None,
    ) -> Result:
        found = self._find("space", space, self._workspace(workspace))
        tag = {"name": name.lower(), "tag_fg": "#FFFFFF", "tag_bg": color}
        self._call("POST", f"/v2/space/{found}/tag", json={"tag": tag})
        return ok({"name": tag["name"], "color": color})

    def update_tag(
        self,
        space: str,
        tag: str,
        name: Optional[str] = None,
        color: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        if not name and not color:
            raise ValueError("Give at least one thing to change.")
        found = self._find("space", space, self._workspace(workspace))
        rows = self._tags(found)
        old = next((t for t in rows if t["name"].lower() == tag.lower()), None)
        if old is None:
            known = ", ".join(t["name"] for t in rows)
            raise ValueError(f"The Space has no tag '{tag}'. There are: {known}.")
        new = {
            "name": (name or old["name"]).lower(),
            "fg_color": old.get("tag_fg") or "#FFFFFF",
            "bg_color": color or old.get("tag_bg") or "#5C7CFA",
        }
        self._call(
            "PUT", f"/v2/space/{found}/tag/{seg(old['name'])}", json={"tag": new}
        )
        return ok({"name": new["name"], "color": new["bg_color"]})

    def delete_tag(
        self, space: str, tag: str, workspace: Optional[str] = None
    ) -> Result:
        found = self._find("space", space, self._workspace(workspace))
        self._call("DELETE", f"/v2/space/{found}/tag/{seg(tag.lower())}")
        return ok({"deleted": tag})

    # ── time tracking ────────────────────────────────────────────────

    def list_time(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
        people: Optional[List[str]] = None,
        task: Optional[str] = None,
        list: Optional[str] = None,
        space: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """The user's last 30 days unless told otherwise."""
        team = self._workspace(workspace)
        if len([p for p in (task, list, space) if p]) > 1:
            raise ValueError("Give one of task, list or space.")
        query: Dict[str, Any] = {"include_location_names": True}
        if start:
            query["start_date"] = to_ms(start)[0] - (0 if len(start) > 10 else 14400000)
        if end:
            query["end_date"] = to_ms(end)[0] + (0 if len(end) > 10 else 71999000)
        if people:
            query["assignee"] = ",".join(str(p) for p in self._people(people, team))
        if task:
            query["task_id"] = self._task_id(task, team)
        for kind, value in (("list", list), ("space", space)):
            if value:
                query[f"{kind}_id"] = self._find(kind, value, team)
        rows = self._call("GET", f"/v2/team/{team}/time_entries", params=query)
        entries = [lean_entry(e) for e in rows.get("data") or []]
        total = sum(e.get("minutes") or 0 for e in entries)
        return ok({"entries": entries, "total_minutes": total})

    def add_time(
        self,
        minutes: int,
        start: str,
        task: Optional[str] = None,
        description: Optional[str] = None,
        billable: bool = False,
        person: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        done = self._call(
            "POST",
            f"/v2/team/{team}/time_entries",
            json=clean(
                {
                    "start": to_ms(start)[0],
                    "duration": int(minutes) * 60000,
                    "tid": self._task_id(task, team) if task else None,
                    "description": description,
                    "billable": billable,
                    "assignee": self._person(person, team) if person else None,
                }
            ),
        )
        return ok(lean_entry(done.get("data") or done))

    def update_time(
        self,
        entry_id: str,
        minutes: Optional[int] = None,
        start: Optional[str] = None,
        task: Optional[str] = None,
        description: Optional[str] = None,
        billable: Optional[bool] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        body = clean(
            {
                "description": description,
                "billable": billable,
                "tid": self._task_id(task, team) if task else None,
            }
        )
        if minutes is not None or start:
            # ClickUp moves both ends together, so the other one is read first.
            old = self._call("GET", f"/v2/team/{team}/time_entries/{seg(entry_id)}")
            was = old.get("data") or {}
            if isinstance(was, list):  # ClickUp documents both shapes
                was = was[0]
            if minutes is None and int(was["duration"]) < 0:
                raise ValueError("This timer still runs. Stop it, or give minutes too.")
            begin = to_ms(start)[0] if start else int(was["start"])
            long = int(minutes) * 60000 if minutes is not None else int(was["duration"])
            body.update(start=begin, end=begin + long)
        if not body:
            raise ValueError("Give at least one thing to change.")
        self._call("PUT", f"/v2/team/{team}/time_entries/{seg(entry_id)}", json=body)
        return ok({"id": entry_id, "changed": [*body]})

    def delete_time(self, entry_id: str, workspace: Optional[str] = None) -> Result:
        team = self._workspace(workspace)
        self._call("DELETE", f"/v2/team/{team}/time_entries/{seg(entry_id)}")
        return ok({"deleted": entry_id})

    def start_timer(
        self,
        task: Optional[str] = None,
        description: Optional[str] = None,
        billable: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        done = self._call(
            "POST",
            f"/v2/team/{team}/time_entries/start",
            json=clean(
                {
                    "tid": self._task_id(task, team) if task else None,
                    "description": description,
                    "billable": billable,
                }
            ),
        )
        return ok(lean_entry(done.get("data") or {}))

    def stop_timer(self, workspace: Optional[str] = None) -> Result:
        team = self._workspace(workspace)
        done = self._call("POST", f"/v2/team/{team}/time_entries/stop")
        return ok(lean_entry(done.get("data") or {}))

    def get_timer(self, workspace: Optional[str] = None) -> Result:
        team = self._workspace(workspace)
        found = self._call("GET", f"/v2/team/{team}/time_entries/current").get("data")
        if not found:
            return ok({"running": False})
        return ok({**lean_entry(found), "running": True})

    # ── goals ────────────────────────────────────────────────────────

    @staticmethod
    def _lean_goal(goal: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": goal.get("id"),
                "name": goal.get("name"),
                "percent": goal.get("percent_completed"),
                "due": from_ms(goal.get("due_date")),
                "owners": names(goal.get("owners")),
                "description": goal.get("description"),
                "url": goal.get("pretty_url"),
                "targets": [
                    {
                        "id": t.get("id"),
                        "name": t.get("name"),
                        "type": t.get("type"),
                        "current": t.get("steps_current"),
                        "end": t.get("steps_end"),
                        "unit": t.get("unit"),
                        "percent": t.get("percent_completed"),
                    }
                    for t in goal.get("key_results") or []
                ],
            }
        )

    def list_goals(
        self, include_completed: bool = False, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        body = self._call(
            "GET",
            f"/v2/team/{team}/goal",
            params={"include_completed": include_completed},
        )
        rows = [*(body.get("goals") or [])]
        for folder in body.get("folders") or []:
            rows += folder.get("goals") or []
        return ok({"goals": [self._lean_goal(g) for g in rows]})

    def get_goal(self, goal_id: str) -> Result:
        body = self._call("GET", f"/v2/goal/{seg(goal_id)}")
        return ok(self._lean_goal(body.get("goal") or {}))

    def create_goal(
        self,
        name: str,
        due_date: str,
        description: str = "",
        owners: Optional[List[str]] = None,
        color: str = "#5C7CFA",
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        people = self._people(owners or ["me"], team)
        body = self._call(
            "POST",
            f"/v2/team/{team}/goal",
            json={
                "name": name,
                "due_date": to_ms(due_date)[0],
                "description": description,
                "multiple_owners": len(people) > 1,
                "owners": people,
                "color": color,
            },
        )
        return ok(self._lean_goal(body.get("goal") or {}))

    def update_goal(
        self,
        goal_id: str,
        name: Optional[str] = None,
        due_date: Optional[str] = None,
        description: Optional[str] = None,
        add_owners: Optional[List[str]] = None,
        remove_owners: Optional[List[str]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        if not any((name, due_date, description, add_owners, remove_owners)):
            raise ValueError("Give at least one thing to change.")
        team = self._workspace(workspace)
        was = self._call("GET", f"/v2/goal/{seg(goal_id)}").get("goal") or {}
        # ClickUp takes the whole goal, so the rest is sent as it was.
        body = self._call(
            "PUT",
            f"/v2/goal/{seg(goal_id)}",
            json={
                "name": name or was.get("name"),
                "due_date": to_ms(due_date)[0]
                if due_date
                else int(was.get("due_date") or 0),
                "description": was.get("description") or ""
                if description is None
                else description,
                "add_owners": self._people(add_owners, team),
                "rem_owners": self._people(remove_owners, team),
                "color": was.get("color") or "#5C7CFA",
            },
        )
        return ok(self._lean_goal(body.get("goal") or {}))

    def delete_goal(self, goal_id: str) -> Result:
        self._call("DELETE", f"/v2/goal/{seg(goal_id)}")
        return ok({"deleted": goal_id})

    def add_goal_target(
        self,
        goal_id: str,
        name: str,
        end: int,
        type: str = "number",
        start: int = 0,
        unit: str = "",
        owners: Optional[List[str]] = None,
        lists: Optional[List[str]] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        body = self._call(
            "POST",
            f"/v2/goal/{seg(goal_id)}/key_result",
            json={
                "name": name,
                "owners": self._people(owners or ["me"], team),
                "type": type,
                "steps_start": start,
                "steps_end": end,
                "unit": unit,
                "task_ids": [],
                "list_ids": [self._find("list", x, team) for x in lists or []],
            },
        )
        made = body.get("key_result") or {}
        return ok({"target_id": made.get("id"), "name": made.get("name")})

    def update_goal_target(
        self, target_id: str, current: int, note: str = ""
    ) -> Result:
        self._call(
            "PUT",
            f"/v2/key_result/{seg(target_id)}",
            json={"steps_current": current, "note": note},
        )
        return ok({"target_id": target_id, "current": current})

    def delete_goal_target(self, target_id: str) -> Result:
        self._call("DELETE", f"/v2/key_result/{seg(target_id)}")
        return ok({"deleted": target_id})

    # ── docs ─────────────────────────────────────────────────────────

    @staticmethod
    def _doc(doc: str, page: Optional[str] = None) -> Tuple[str, str]:
        """Doc and page ids, also from a link."""
        link = _DOC_LINK.search(doc) if "://" in doc else None
        found = link[1] if link else doc.strip()
        if not found:
            raise ValueError("Say which Doc: its id or link.")
        return seg(found), str(page or (link[2] if link else "") or "").strip()

    def list_docs(
        self,
        search: Optional[str] = None,
        list: Optional[str] = None,
        folder: Optional[str] = None,
        space: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """``search`` looks at the names, over up to ten pages."""
        team = self._workspace(workspace)
        query: Dict[str, Any] = {"limit": within(limit), "cursor": page}
        for kind, value in (("list", list), ("folder", folder), ("space", space)):
            if value:
                query["parent_id"] = self._find(kind, value, team)
                query["parent_type"] = kind.upper()
                break
        wanted = str(search or "").lower().split()
        rows: List[Dict[str, Any]] = []
        more = None
        for _step in range(_TASK_PAGES if wanted else 1):
            body = self._call("GET", f"/v3/workspaces/{team}/docs", params=query)
            rows += [
                d
                for d in body.get("docs") or []
                if all(w in str(d.get("name") or "").lower() for w in wanted)
            ]
            more = body.get("next_cursor")
            if not more or len(rows) >= within(limit):
                break
            query["cursor"] = more
        docs = [
            compact(
                {
                    "id": d.get("id"),
                    "name": d.get("name"),
                    "created": from_ms(d.get("date_created")),
                    "updated": from_ms(d.get("date_updated")),
                    "url": f"https://app.clickup.com/{team}/v/dc/{d.get('id')}",
                }
            )
            for d in rows
        ]
        return ok(clean({"docs": docs, "next": more}))

    def get_doc(
        self, doc: str, page_id: Optional[str] = None, workspace: Optional[str] = None
    ) -> Result:
        """One page, or the Doc with all its pages."""
        team = self._workspace(workspace)
        found, wanted = self._doc(doc, page_id)
        base = f"/v3/workspaces/{team}/docs/{found}"
        form = {"content_format": "text/md"}

        def lean(page: Dict[str, Any]) -> Dict[str, Any]:
            return compact(
                {
                    "page_id": page.get("id"),
                    "name": page.get("name"),
                    "content": page.get("content"),
                    "updated": from_ms(page.get("date_updated")),
                    "pages": [lean(p) for p in page.get("pages") or []],
                }
            )

        if wanted:
            return ok(
                lean(self._call("GET", f"{base}/pages/{seg(wanted)}", params=form))
            )
        body = self._call("GET", base)
        pages = self._call(
            "GET", f"{base}/pages", params={**form, "max_page_depth": -1}
        )
        rows = pages if isinstance(pages, type([])) else pages.get("pages") or []
        return ok(
            {
                "id": body.get("id"),
                "name": body.get("name"),
                "pages": [lean(p) for p in rows],
            }
        )

    def create_doc(
        self,
        name: str,
        content: Optional[str] = None,
        list: Optional[str] = None,
        folder: Optional[str] = None,
        space: Optional[str] = None,
        private: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        parent = None
        for kind, value in (("list", list), ("folder", folder), ("space", space)):
            if value:
                parent = {"id": self._find(kind, value, team), "type": kind.upper()}
                break
        made = self._call(
            "POST",
            f"/v3/workspaces/{team}/docs",
            json=clean(
                {
                    "name": name,
                    "parent": parent,
                    "create_page": not content,
                    "visibility": "PRIVATE" if private else "PUBLIC",
                }
            ),
        )
        url = f"https://app.clickup.com/{team}/v/dc/{made['id']}"
        out = {"id": made["id"], "name": name, "url": url}
        if content:
            page = self.create_doc_page(made["id"], name, content, workspace=team)
            out["page_id"] = page["result"]["page_id"]
        return ok(out)

    def create_doc_page(
        self,
        doc: str,
        name: str,
        content: str = "",
        parent_page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        made = self._call(
            "POST",
            f"/v3/workspaces/{team}/docs/{self._doc(doc)[0]}/pages",
            json=clean(
                {
                    "name": name,
                    "content": content,
                    "content_format": "text/md",
                    "parent_page_id": parent_page,
                }
            ),
        )
        return ok({"page_id": made.get("id"), "name": made.get("name")})

    def update_doc_page(
        self,
        doc: str,
        page_id: str,
        content: Optional[str] = None,
        mode: str = "replace",
        name: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        if mode not in ("replace", "append", "prepend"):
            raise ValueError("mode is replace, append or prepend.")
        body = clean({"name": name, "content": content})
        if not body:
            raise ValueError("Give at least one thing to change.")
        if content is not None:
            body.update(content_edit_mode=mode, content_format="text/md")
        team = self._workspace(workspace)
        self._call(
            "PUT",
            f"/v3/workspaces/{team}/docs/{self._doc(doc)[0]}/pages/{seg(page_id)}",
            json=body,
        )
        return ok({"page_id": page_id, "changed": True})

    def delete_doc_page(
        self, doc: str, page_id: str, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        self._call(
            "DELETE",
            f"/v3/workspaces/{team}/docs/{self._doc(doc)[0]}/pages/{seg(page_id)}",
        )
        return ok({"deleted": page_id})

    # ── chat ─────────────────────────────────────────────────────────

    def _chat(self, team: str) -> str:
        return f"/v3/workspaces/{team}/chat"

    def _channels(self, team: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        cursor = None
        for _step in range(_TASK_PAGES):
            body = self._call(
                "GET",
                f"{self._chat(team)}/channels",
                params={"limit": 100, "cursor": cursor},
            )
            rows += body.get("data") or []
            cursor = body.get("next_cursor")
            if not cursor:
                break
        return rows

    def list_channels(
        self, unread_only: bool = False, workspace: Optional[str] = None
    ) -> Result:
        rows = [
            compact(
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "type": c.get("type"),
                    "topic": c.get("topic"),
                    "unread": (c.get("counts") or {}).get("num_unread") or None,
                    "mentions": (c.get("counts") or {}).get("mention_count") or None,
                }
            )
            for c in self._channels(self._workspace(workspace))
        ]
        if unread_only:
            rows = [r for r in rows if r.get("unread") or r.get("mentions")]
        return ok({"channels": rows})

    def _channel(
        self, channel: Optional[str], people: Optional[List[str]], team: str
    ) -> str:
        """A Channel by id or name, or the direct message with people."""
        if bool(channel) == bool(people):
            raise ValueError("Give channel or people.")
        if people:
            made = self._call(
                "POST",
                f"{self._chat(team)}/channels/direct_message",
                json={"user_ids": [str(p) for p in self._people(people, team)]},
            )
            return made["data"]["id"]
        given = str(channel).strip().lstrip("#")
        rows = self._channels(team)
        low = given.lower()
        for row in rows:
            if low in (str(row.get("id")).lower(), str(row.get("name")).lower()):
                return row["id"]
        known = ", ".join(str(r.get("name")) for r in rows if r.get("name"))[:600]
        raise ValueError(f"There is no Channel '{given}'. There are: {known}.")

    def _lean_message(self, message: Dict[str, Any], team: str) -> Dict[str, Any]:
        people = {str(p.get("id")): p.get("username") for p in self._members(team)}
        by = str(message.get("user_id") or "")
        return compact(
            {
                "id": message.get("id"),
                "by": people.get(by, by),
                "text": message.get("content"),
                "at": from_ms(message.get("date")),
                "replies": message.get("replies_count") or None,
            }
        )

    def list_messages(
        self,
        channel: Optional[str] = None,
        people: Optional[List[str]] = None,
        message_id: Optional[str] = None,
        limit: int = 30,
        page: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        """Messages of a Channel or person, or the replies to a message."""
        team = self._workspace(workspace)
        if message_id:
            path = f"{self._chat(team)}/messages/{seg(message_id)}/replies"
        else:
            found = self._channel(channel, people, team)
            path = f"{self._chat(team)}/channels/{seg(found)}/messages"
        body = self._call(
            "GET",
            path,
            params={
                "limit": within(limit),
                "cursor": page,
                "content_format": "text/md",
            },
        )
        rows = [self._lean_message(m, team) for m in body.get("data") or []]
        return ok(clean({"messages": rows, "next": body.get("next_cursor")}))

    def send_chat_message(
        self,
        text: str,
        channel: Optional[str] = None,
        people: Optional[List[str]] = None,
        reply_to: Optional[str] = None,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        if reply_to:
            path = f"{self._chat(team)}/messages/{seg(reply_to)}/replies"
        else:
            found = self._channel(channel, people, team)
            path = f"{self._chat(team)}/channels/{seg(found)}/messages"
        done = self._call(
            "POST",
            path,
            json={"type": "message", "content": text, "content_format": "text/md"},
        )
        return ok(self._lean_message(done, team))

    def update_message(
        self, message_id: str, text: str, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        self._call(
            "PATCH",
            f"{self._chat(team)}/messages/{seg(message_id)}",
            json={"content": text, "content_format": "text/md"},
        )
        return ok({"id": message_id, "changed": True})

    def delete_message(
        self, message_id: str, workspace: Optional[str] = None
    ) -> Result:
        team = self._workspace(workspace)
        self._call("DELETE", f"{self._chat(team)}/messages/{seg(message_id)}")
        return ok({"deleted": message_id})

    def create_channel(
        self,
        name: str,
        topic: Optional[str] = None,
        people: Optional[List[str]] = None,
        private: bool = False,
        workspace: Optional[str] = None,
    ) -> Result:
        team = self._workspace(workspace)
        made = self._call(
            "POST",
            f"{self._chat(team)}/channels",
            json=clean(
                {
                    "name": name,
                    "topic": topic,
                    "user_ids": [str(p) for p in self._people(people, team)] or None,
                    "visibility": "PRIVATE" if private else "PUBLIC",
                }
            ),
        )["data"]
        return ok({"id": made.get("id"), "name": made.get("name")})


def account_of(client: ClickUpClient, credential: Dict[str, Any], wanted: str) -> None:
    """Fill in who signed in, and the Workspace to work in."""
    me = client._call("GET", "/v2/user").get("user") or {}
    credential.update(
        user_id=text(me.get("id")),
        name=text(me.get("username")),
        email=text(me.get("email")),
    )
    found = client._workspace(wanted)
    team = next(t for t in client._workspaces() if str(t["id"]) == found)
    credential.update(workspace_id=found, workspace=text(team.get("name")))
