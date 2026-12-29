"""n8n client: workflows, executions, data tables, projects and AI agents.

One account = one API key of one n8n server, on n8n Cloud or self-hosted.
Servers have different versions, and an older one does not know the newer
requests. n8n has no request that starts a workflow: a workflow is started
through its own webhook or chat address.
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    ApiError,
    RestClient,
    RestCredential,
    clean,
    compact,
    ok,
    pick,
    save_file,
    seg,
    text,
    within,
)

API = "/api/v1"
MOST = 250  # rows in one answer
RUN_TIMEOUT = 300.0
# The parts of n8n's own pages, to cut from an address that was copied there.
_PAGES = re.compile(
    r"/(home|workflows?|settings|api|projects?|signin|setup|credentials|executions|"
    r"templates|webhook|personal|shared|insights|variables|agents?)(/.*)?$"
)
_LOCAL = re.compile(r"(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)")
# The settings of a workflow that may be written. A server refuses unknown ones.
SETTINGS = (
    "saveExecutionProgress",
    "saveManualExecutions",
    "saveDataErrorExecution",
    "saveDataSuccessExecution",
    "executionTimeout",
    "errorWorkflow",
    "timezone",
    "executionOrder",
    "callerPolicy",
    "callerIds",
    "timeSavedMode",
    "timeSavedPerExecution",
    "availableInMCP",
)
CONDITIONS = {
    "=": "eq",
    "!=": "neq",
    ">": "gt",
    ">=": "gte",
    "<": "lt",
    "<=": "lte",
    "like": "ilike",
}
WEBHOOK = "n8n-nodes-base.webhook"
CHAT = "@n8n/n8n-nodes-langchain.chatTrigger"
FORM = "n8n-nodes-base.formTrigger"


@dataclass
class N8nCredential(RestCredential):
    url: str = ""


N8N = IntegrationSpec(
    name="n8n",
    platform_id="n8n",
    cred_class=N8nCredential,
    cred_file="n8n.json",
)


# ── values ──────────────────────────────────────────────────────────────


def server_of(value: str) -> str:
    """The address of the server from whatever page was copied."""
    given = str(value or "").strip()
    if not given:
        raise ValueError("Type the address of your n8n server.")
    if "://" not in given:
        given = f"{'http' if _LOCAL.match(given) else 'https'}://{given}"
    parts = urlparse(given)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(
            "This is no server address. It looks like https://acme.app.n8n.cloud or "
            "http://localhost:5678."
        )
    host = parts.netloc.rsplit("@", 1)[-1].lower()
    return f"{parts.scheme}://{host}{_PAGES.sub('', parts.path).rstrip('/')}"


def user_in(key: str) -> str:
    """The user id inside an API key, which is a signed JSON token. Keys of old
    servers are not."""
    try:
        middle = key.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4)))
        return text(data.get("sub"))
    except (IndexError, ValueError, AttributeError):
        return ""


def moment(value: Optional[str], end: bool = False) -> Optional[str]:
    """ISO time in UTC for a date or a date and time. ``end`` of a day."""
    if not value:
        return None
    given = str(value).strip()
    try:
        when = datetime.fromisoformat(given.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"'{given}' is not a date such as 2027-01-15.") from None
    if end and len(given) == 10:
        when += timedelta(days=1)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def workflow_of(value: Any) -> Dict[str, Any]:
    """A workflow as n8n exports it: an object, JSON text or a .json file."""
    found = value
    if isinstance(value, str):
        given = value.strip()
        try:
            if given.startswith("{"):
                found = json.loads(given)
            else:
                found = json.loads(Path(given).expanduser().read_text(encoding="utf-8"))
        except OSError as e:
            raise ValueError(f"Could not read {given}: {e.strerror or e}") from None
        except ValueError as e:
            raise ValueError(f"The workflow is no valid JSON: {e}") from None
    if not isinstance(found, dict) or not isinstance(found.get("nodes"), list):
        raise ValueError('A workflow has a "nodes" list and "connections".')
    return found


def writable(workflow: Dict[str, Any], name: Optional[str] = None) -> Dict[str, Any]:
    """Only the parts that n8n takes back."""
    settings = workflow.get("settings") or {}
    return {
        "name": name or workflow.get("name") or "New workflow",
        "nodes": workflow["nodes"],
        "connections": workflow.get("connections") or {},
        "settings": {k: v for k, v in settings.items() if k in SETTINGS}
        or {"executionOrder": "v1"},
    }


def filter_of(where: Dict[str, Any], any_of_them: bool = False) -> Dict[str, Any]:
    """``{"status": "open", "visits": {">": 3}}`` as n8n writes it."""
    rows = []
    for column, value in where.items():
        pairs = value.items() if isinstance(value, dict) else [("=", value)]
        for sign, one in pairs:
            if sign not in CONDITIONS:
                raise ValueError(f"A condition is one of {', '.join(CONDITIONS)}.")
            rows.append(
                {"columnName": column, "condition": CONDITIONS[sign], "value": one}
            )
    return {"type": "or" if any_of_them else "and", "filters": rows}


def lean_execution(row: Dict[str, Any]) -> Dict[str, Any]:
    out = pick(row, "id", "status", "mode", "workflowId", "startedAt", "stoppedAt")
    named = row.get("workflowData") or {}
    return compact(
        {
            **out,
            # Older servers do not say a status.
            "status": row.get("status")
            or ("success" if row.get("finished") else "unknown"),
            "workflow": named.get("name"),
            "waits_until": row.get("waitTill"),
            "retry_of": row.get("retryOf"),
        }
    )


def error_of(error: Any) -> Dict[str, Any]:
    error = error if isinstance(error, dict) else {}
    node = error.get("node")
    return compact(
        {
            "message": error.get("message"),
            "why": error.get("description"),
            "node": node.get("name") if isinstance(node, dict) else node,
        }
    )


def items_in(run: Dict[str, Any]) -> List[Any]:
    """The items one node put out, over all its outputs."""
    return [
        item.get("json")
        for outputs in (run.get("data") or {}).values()
        for branch in outputs or []
        for item in branch or []
        if isinstance(item, dict)
    ]


@register_client
class N8nClient(RestClient):
    spec = N8N
    PLATFORM_ID = N8N.platform_id
    SERVICE = "n8n"
    CREDENTIAL = N8nCredential
    HINTS = {404: "Check the id. An older n8n server does not know every action."}

    def _base(self) -> str:
        return f"{self._load().url}{API}"

    def _auth(self, token: str) -> Dict[str, str]:
        return {"X-N8N-API-KEY": token}

    def _problem(self, response: httpx.Response, body: Any) -> str:
        said = super()._problem(response, body)
        if said in ("Forbidden", "n8n returned HTTP 403"):
            return "The API key has no scope for this. Make one with all scopes."
        if not said and isinstance(body, str) and body.lstrip()[:1] == "<":
            return "This address answers with a web page. It is no n8n server."
        return said

    def _pages(
        self, path: str, most: int, **params: Any
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Up to ``most`` rows, and the cursor of the rest."""
        rows: List[Dict[str, Any]] = []
        cursor = params.pop("cursor", None)
        while True:
            query = {**params, "limit": min(MOST, most - len(rows)), "cursor": cursor}
            body = self._call("GET", path, params=query)
            rows += body.get("data") or []
            cursor = body.get("nextCursor") or None
            if not cursor or len(rows) >= most:
                return rows, cursor

    # ── who and what ─────────────────────────────────────────────────

    def find_user(self) -> Dict[str, Any]:
        """Who the key belongs to, as far as it may tell."""
        self._call("GET", "/workflows", params={"limit": 1})
        found = {"id": user_in(self._load().access_token)}
        if found["id"]:
            try:
                found = {**self._call("GET", f"/users/{seg(found['id'])}"), **found}
            except ApiError:
                pass  # only owners may read users
        return found

    def get_account(self) -> Result:
        cred = self._load()
        out: Dict[str, Any] = {"server": cred.url, "user": cred.email or cred.name}
        try:
            scopes = (self._call("GET", "/discover").get("data") or {}).get("scopes")
            out["key_may"] = scopes
        except ApiError as e:
            if e.status not in (403, 404):
                raise
        return ok(compact(out))

    def list_users(self, limit: int = 100) -> Result:
        rows, _more = self._pages("/users", within(limit, 1000), includeRole="true")
        keep = ("id", "email", "firstName", "lastName", "role", "isPending")
        return ok({"users": [pick(u, *keep) for u in rows]})

    def get_insights(
        self,
        since: Optional[str] = None,
        until: Optional[str] = None,
        project: Optional[str] = None,
    ) -> Result:
        params = {
            "startDate": moment(since),
            "endDate": moment(until, end=True),
            "projectId": self._project(project) if project else None,
        }
        found = self._call("GET", "/insights/summary", params=params)
        return ok(
            {
                name: {
                    "value": v.get("value"),
                    "change": v.get("deviation"),
                    "unit": v.get("unit"),
                }
                for name, v in found.items()
                if isinstance(v, dict)
            }
        )

    def run_audit(self, categories: Optional[List[str]] = None) -> Result:
        """n8n's own check for risks: old credentials, open webhooks..."""
        options = clean({"categories": categories or None})
        body = {"additionalOptions": options} if options else {}
        found = self._call("POST", "/audit", json=body, timeout=RUN_TIMEOUT)
        reports = []
        for name, report in found.items() if isinstance(found, dict) else []:
            for section in report.get("sections") or []:
                places = section.get("location") or []
                reports.append(
                    compact(
                        {
                            "report": name,
                            **pick(section, "title", "description", "recommendation"),
                            "places": [
                                p.get("workflowName")
                                or p.get("name")
                                or p.get("nodeType")
                                for p in places[:20]
                            ],
                            "count": len(places),
                        }
                    )
                )
        return ok({"findings": reports})

    # ── names to ids ─────────────────────────────────────────────────

    @staticmethod
    def _one(rows: List[Dict[str, Any]], given: str, kind: str) -> Dict[str, Any]:
        wanted = given.lower()
        hits = [r for r in rows if str(r.get("id")) == given]
        hits = hits or [
            r for r in rows if str(r.get("name") or r.get("key")).lower() == wanted
        ]
        if len(hits) == 1:
            return hits[0]
        if hits:
            ids = ", ".join(str(r["id"]) for r in hits)
            raise ValueError(f"Several are named '{given}': {ids}. Give the id.")
        seen = ", ".join(str(r.get("name") or r.get("key")) for r in rows[:30])
        raise ValueError(f"There is no {kind} '{given}'. There are: {seen or 'none'}.")

    def _workflow(self, workflow: Any) -> str:
        """By link, id or name."""
        given = text(workflow)
        link = re.search(r"/workflow/([A-Za-z0-9_-]+)", given)
        if link:
            return link.group(1)
        # n8n's ids are numbers, or 16 letters and digits of both cases.
        mixed = all(re.search(p, given) for p in ("[A-Z]", "[a-z]", "[0-9]"))
        if given.isdigit() or (re.fullmatch(r"[A-Za-z0-9]{16}", given) and mixed):
            return given
        rows, _more = self._pages("/workflows", 1000)
        return str(self._one(rows, given, "workflow")["id"])

    def _project(self, project: str) -> str:
        rows, _more = self._pages("/projects", 1000)
        return str(self._one(rows, text(project), "project")["id"])

    def _place(self, project: str) -> str:
        """For folders: the user's own project has a fixed name, so it can be
        used on plans that do not list projects."""
        own = text(project).lower() == "personal"
        return "personal" if own else self._project(project)

    def _tags(self) -> List[Dict[str, Any]]:
        return self._pages("/tags", 1000)[0]

    # ── workflows ────────────────────────────────────────────────────

    def _url(self, workflow: Dict[str, Any]) -> str:
        return f"{self._load().url}/workflow/{workflow.get('id')}"

    def _starts(self, workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The nodes that start a workflow, with their addresses."""
        out = []
        for node in workflow.get("nodes") or []:
            kind = str(node.get("type"))
            starts = kind.lower().endswith("trigger") or kind == WEBHOOK
            if node.get("disabled") or not starts:
                continue
            params = node.get("parameters") or {}
            row: Dict[str, Any] = {"node": node.get("name"), "type": kind}
            if kind == WEBHOOK:
                method = params.get("httpMethod") or "GET"
                row["method"] = method if isinstance(method, str) else method[0]
                row["url"] = self._webhook(workflow, node, text(params.get("path")))
                row["needs"] = params.get("authentication")
            elif kind == CHAT:
                row["url"] = self._webhook(workflow, node, "chat", False)
                row["public"] = bool(params.get("public"))
            elif kind == FORM:
                path = text(
                    (params.get("options") or {}).get("path") or params.get("path")
                )
                row["url"] = f"{self._load().url}/form/{path or node.get('webhookId')}"
            if row.get("needs") == "none":
                del row["needs"]
            out.append(compact(row))
        return out

    def _webhook(
        self,
        workflow: Dict[str, Any],
        node: Dict[str, Any],
        path: str,
        full: bool = True,
    ) -> str:
        """As n8n builds the address of a published workflow."""
        base = f"{self._load().url}/webhook"
        own = node.get("webhookId")
        if not own:
            name = quote(str(node.get("name")).lower(), safe="")
            return f"{base}/{workflow.get('id')}/{name}/{path}"
        variable = path.startswith(":") or "/:" in path
        if full and not variable:
            return f"{base}/{path or own}"
        return f"{base}/{own}/{path}"

    def _lean(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                **pick(row, "id", "name", "updatedAt"),
                "active": bool(row.get("active")),
                "archived": row.get("isArchived") or None,
                "tags": [t.get("name") for t in row.get("tags") or []],
                "link": self._url(row),
            }
        )

    def list_workflows(
        self,
        words: Optional[str] = None,
        active: Optional[bool] = None,
        tag: Optional[str] = None,
        project: Optional[str] = None,
        limit: int = 100,
        cursor: Optional[str] = None,
    ) -> Result:
        params = {
            "active": None if active is None else str(active).lower(),
            "tags": tag,
            "projectId": self._project(project) if project else None,
            "cursor": cursor,
        }
        if words:
            # An old server compares whole names only, so look through all.
            rows, _more = self._pages("/workflows", 2000, **params)
            rows = [r for r in rows if words.lower() in str(r.get("name")).lower()]
            found = [self._lean(r) for r in rows[: within(limit, MOST)]]
            return ok({"workflows": found, "total": len(rows)})
        rows, more = self._pages("/workflows", within(limit, MOST), **params)
        return ok(clean({"workflows": [self._lean(r) for r in rows], "next": more}))

    def _read(self, workflow: Any) -> Dict[str, Any]:
        return self._call("GET", f"/workflows/{seg(self._workflow(workflow))}")

    def get_workflow(
        self, workflow: str, whole: bool = False, save_to: Optional[str] = None
    ) -> Result:
        """``whole`` for the definition that update_workflow takes."""
        found = self._read(workflow)
        out = self._lean(found)
        definition = writable(found)
        if save_to:
            data = json.dumps(definition, ensure_ascii=False, indent=2).encode("utf-8")
            return ok({**out, "file": save_file(save_to, f"{out['name']}.json", data)})
        out["starts"] = self._starts(found)
        if whole:
            return ok({**out, "definition": definition})
        out["nodes"] = [
            compact(
                {
                    **pick(n, "name", "type"),
                    "off": n.get("disabled") or None,
                    "credentials": [
                        c.get("name") for c in (n.get("credentials") or {}).values()
                    ],
                }
            )
            for n in found.get("nodes") or []
        ]
        return ok(out)

    def create_workflow(
        self, workflow: Any, name: Optional[str] = None, project: Optional[str] = None
    ) -> Result:
        body = writable(workflow_of(workflow), name)
        if project:
            body["projectId"] = self._project(project)
        made = self._lean(self._call("POST", "/workflows", json=body))
        made["note"] = "It is off. Turn it on with set_n8n_workflow_active."
        return ok(made)

    def update_workflow(
        self,
        workflow: str,
        definition: Any = None,
        name: Optional[str] = None,
        settings: Optional[Dict[str, Any]] = None,
        only_draft: bool = False,
    ) -> Result:
        """An active workflow runs the new version at once, unless
        ``only_draft``."""
        if definition is None and not name and not settings:
            raise ValueError("Give at least one thing to change.")
        now = self._read(workflow)
        source = {**now, **workflow_of(definition)} if definition is not None else now
        body = writable(
            source, name or (now.get("name") if definition is None else None)
        )
        if settings:
            wrong = set(settings) - set(SETTINGS)
            if wrong:
                raise ValueError(
                    f"settings are {', '.join(SETTINGS)}, not {wrong.pop()}."
                )
            body["settings"].update(settings)
        done = self._call(
            "PUT",
            f"/workflows/{seg(now['id'])}",
            params={"publishIfActive": "false"} if only_draft else None,
            json=body,
        )
        return ok(self._lean(done))

    def set_workflow_active(self, workflow: str, active: bool = True) -> Result:
        """Servers since version 2 call this publishing."""
        found = self._workflow(workflow)
        path = f"/workflows/{seg(found)}"
        try:
            step = "publish" if active else "unpublish"
            done = self._call("POST", f"{path}/{step}", json={})
        except ApiError as e:
            if e.status not in (404, 405):
                raise
            step = "activate" if active else "deactivate"
            done = self._call("POST", f"{path}/{step}")
        return ok(self._lean({"id": found, **done}))

    def run_workflow(
        self,
        workflow: str,
        data: Optional[Dict[str, Any]] = None,
        message: Optional[str] = None,
        session: Optional[str] = None,
        node: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        wait_seconds: int = 120,
    ) -> Result:
        """Through its webhook, or its chat when there is a ``message``."""
        found = self._read(workflow)
        starts = [s for s in self._starts(found) if s["type"] in (WEBHOOK, CHAT)]
        if node:
            starts = [s for s in starts if s["node"].lower() == node.strip().lower()]
        elif message is not None:
            starts = [s for s in starts if s["type"] == CHAT] or starts
        else:
            starts = [s for s in starts if s["type"] == WEBHOOK] or starts
        if not starts:
            raise ValueError(
                "n8n starts a workflow from outside only through a Webhook or a public "
                "Chat Trigger node, and this one has none"
                f"{f' named {node!r}' if node else ''}. Add a Webhook node, or run it "
                f"in n8n: {self._url(found)}"
            )
        if not found.get("active"):
            raise ValueError(
                "The workflow is off. Turn it on with set_n8n_workflow_active first."
            )
        start = starts[0]
        if start.get("needs") and not headers:
            raise ValueError(
                f"The webhook asks for its own sign-in ({start['needs']}). Give it in "
                "headers."
            )
        if start["type"] == CHAT:
            if not start.get("public"):
                raise ValueError("The chat of this workflow is not public.")
            session = session or f"craftbot-{time.time_ns()}"
            method, sent = (
                "POST",
                {
                    "action": "sendMessage",
                    "sessionId": session,
                    "chatInput": message or json.dumps(data or {}, ensure_ascii=False),
                },
            )
        else:
            method, sent = start["method"], dict(data or {})
            if message is not None:
                sent["message"] = message
        url, sent = self._filled(start["url"], sent)
        inside = method in ("POST", "PUT", "PATCH")
        try:
            answer = self._call(
                method,
                url,
                json=sent if inside else None,
                params=None if inside else sent,
                headers=headers,
                auth=False,
                safe=False,
                timeout=float(within(wait_seconds, 600)),
                raw=True,
            )
        except ApiError as e:
            if e.status in (401, 403):
                raise ValueError(
                    "The webhook refused the sign-in in headers."
                ) from None
            if e.status >= 500:
                raise ValueError(
                    f"The workflow failed: {e}. get_n8n_execution says why; "
                    "list_n8n_executions has its id."
                ) from None
            raise
        return ok(
            compact(
                {
                    "started": found.get("name"),
                    "answer": self._read_answer(answer),
                    "session": session if start["type"] == CHAT else None,
                    "note": "The answer is what the workflow sends back. "
                    "list_n8n_executions shows how it went.",
                }
            )
        )

    @staticmethod
    def _filled(url: str, data: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        """Put values into an address such as ``/orders/:id``."""
        left = dict(data)

        def fill(hit: "re.Match[str]") -> str:
            name = hit.group(1)
            if name not in left:
                raise ValueError(f"The address of the webhook needs '{name}' in data.")
            return "/" + seg(left.pop(name))

        head, tail = url.split("/webhook/", 1)
        return (
            f"{head}/webhook/{re.sub(r'/:([A-Za-z_][A-Za-z0-9_]*)', fill, '/' + tail)[1:]}",
            left,
        )

    @staticmethod
    def _read_answer(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            kind = response.headers.get("content-type", "")
            if response.content and not kind.startswith("text/"):
                return f"{len(response.content)} bytes of {kind or 'unknown data'}"
            return response.text[:20_000] or None

    def copy_workflow(
        self, workflow: str, name: str, project: Optional[str] = None
    ) -> Result:
        found = self._read(workflow)
        nodes = []
        for node in found.get("nodes") or []:
            # Two workflows cannot share a webhook address.
            row = {k: v for k, v in node.items() if k != "webhookId"}
            params = dict(row.get("parameters") or {})
            if row.get("type") == WEBHOOK and params.get("path"):
                # Only the first part changes; ``:id`` in it is a variable.
                first, slash, rest = str(params["path"]).partition("/")
                mark = f"{time.time_ns() % 10**8:08d}"
                if first.startswith(":"):
                    params["path"] = f"copy-{mark}/{params['path']}"
                else:
                    params["path"] = f"{first}-{mark}{slash}{rest}"
                row["parameters"] = params
            nodes.append(row)
        return self.create_workflow({**found, "nodes": nodes}, name, project)

    def set_workflow_archived(self, workflow: str, archived: bool = True) -> Result:
        found = self._workflow(workflow)
        step = "archive" if archived else "unarchive"
        self._call("POST", f"/workflows/{seg(found)}/{step}")
        return ok({"id": found, "archived": archived})

    def delete_workflow(self, workflow: str) -> Result:
        """n8n deletes no workflow that is on, so it is turned off first."""
        now = self._read(workflow)
        if now.get("active"):
            self.set_workflow_active(now["id"], False)
        for left in range(5, -1, -1):
            try:
                self._call("DELETE", f"/workflows/{seg(now['id'])}")
                break
            except ApiError as e:
                # Turning it off takes the server a moment.
                if e.status not in (400, 409) or not left or not now.get("active"):
                    raise
                time.sleep(2)
        return ok({"deleted": now["id"], "name": now.get("name")})

    def list_versions(self, workflow: str, limit: int = 20) -> Result:
        path = f"/workflows/{seg(self._workflow(workflow))}/history"
        rows, _more = self._pages(path, within(limit, MOST))
        keep = ("versionId", "createdAt", "authors", "name", "description")
        return ok({"versions": [pick(v, *keep) for v in rows]})

    def restore_version(self, workflow: str, version_id: str) -> Result:
        now = self._read(workflow)
        path = f"/workflows/{seg(now['id'])}"
        old = self._call("GET", f"{path}/versions/{seg(version_id)}")
        parts = {k: old.get(k) or v for k, v in (("nodes", []), ("connections", {}))}
        body = writable({**now, **parts})
        return ok(self._lean(self._call("PUT", path, json=body)))

    def get_dependencies(self, workflow: str) -> Result:
        """Credentials, tables and other workflows it needs, or that need it."""
        path = f"/workflows/{seg(self._workflow(workflow))}/dependencies"
        rows, _more = self._pages(path, 1000)
        return ok({"dependencies": [pick(d, "type", "id", "name") for d in rows]})

    # ── executions ───────────────────────────────────────────────────

    def list_executions(
        self,
        workflow: Optional[str] = None,
        status: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 20,
        cursor: Optional[str] = None,
    ) -> Result:
        params = {
            "workflowId": self._workflow(workflow) if workflow else None,
            "status": status,
            "startedAfter": moment(since),
            "startedBefore": moment(until, end=True),
            "cursor": cursor,
        }
        rows, more = self._pages("/executions", within(limit, MOST), **params)
        found = [lean_execution(r) for r in rows]
        if found and not workflow:
            names = {
                str(w["id"]): w.get("name") for w in self._pages("/workflows", 1000)[0]
            }
            for row in found:
                row.setdefault("workflow", names.get(str(row.get("workflowId"))))
        return ok(clean({"executions": found, "next": more}))

    def get_execution(self, execution_id: str, items: int = 5) -> Result:
        """How each node went, the error, and what the last node put out."""
        path = f"/executions/{seg(execution_id)}"
        found = self._call("GET", path, params={"includeData": "true"})
        out = lean_execution(found)
        result = (found.get("data") or {}).get("resultData") or {}
        last = result.get("lastNodeExecuted")
        nodes = []
        for name, runs in (result.get("runData") or {}).items():
            run = runs[-1] if runs else {}
            nodes.append(
                compact(
                    {
                        "node": name,
                        "runs": len(runs) if len(runs) > 1 else None,
                        "ms": run.get("executionTime"),
                        "items": len(items_in(run)),
                        "error": error_of(run.get("error")),
                    }
                )
            )
        out["nodes"] = nodes
        if last:
            runs = (result.get("runData") or {}).get(last) or [{}]
            out["last_node"] = last
            out["output"] = items_in(runs[-1])[: within(items, 100)]
        out["error"] = error_of(result.get("error"))
        if found.get("dataTooLargeToDisplay"):
            out["note"] = f"The data is too large for the API. See {self._load().url}."
        return ok(compact(out))

    def retry_execution(self, execution_id: str, newest_version: bool = True) -> Result:
        """Goes on at the node that failed."""
        path = f"/executions/{seg(execution_id)}/retry"
        done = self._call("POST", path, json={"loadWorkflow": newest_version})
        return ok(lean_execution(done))

    def stop_execution(self, execution_id: str) -> Result:
        done = self._call("POST", f"/executions/{seg(execution_id)}/stop")
        return ok({"stopped": execution_id, "status": done.get("status")})

    def stop_executions(
        self,
        workflow: Optional[str] = None,
        waiting_too: bool = False,
    ) -> Result:
        body = {
            "status": ["queued", "running", *(["waiting"] if waiting_too else [])],
            "workflowId": self._workflow(workflow) if workflow else None,
        }
        done = self._call("POST", "/executions/stop", json=clean(body))
        return ok({"stopped": done.get("stopped", 0)})

    def delete_execution(self, execution_id: str) -> Result:
        self._call("DELETE", f"/executions/{seg(execution_id)}")
        return ok({"deleted": execution_id})

    # ── tags and variables ───────────────────────────────────────────

    def list_tags(self) -> Result:
        return ok({"tags": [pick(t, "id", "name") for t in self._tags()]})

    def create_tag(self, name: str) -> Result:
        return ok(pick(self._call("POST", "/tags", json={"name": name}), "id", "name"))

    def rename_tag(self, tag: str, name: str) -> Result:
        found = self._one(self._tags(), text(tag), "tag")["id"]
        self._call("PUT", f"/tags/{seg(found)}", json={"name": name})
        return ok({"id": found, "name": name})

    def delete_tag(self, tag: str) -> Result:
        found = self._one(self._tags(), text(tag), "tag")["id"]
        self._call("DELETE", f"/tags/{seg(found)}")
        return ok({"deleted": found})

    def set_workflow_tags(
        self,
        workflow: str,
        add: Optional[List[str]] = None,
        remove: Optional[List[str]] = None,
    ) -> Result:
        """New tags are made on the way."""
        if not add and not remove:
            raise ValueError("Give tags to add or to remove.")
        path = f"/workflows/{seg(self._workflow(workflow))}/tags"
        now = {t["name"].lower(): t["id"] for t in self._call("GET", path) or []}
        known = {t["name"].lower(): t["id"] for t in self._tags()}
        for name in remove or []:
            now.pop(name.strip().lower(), None)
        for name in add or []:
            key = name.strip().lower()
            if key not in known:
                made = self._call("POST", "/tags", json={"name": name.strip()})
                known[key] = made["id"]
            now[key] = known[key]
        done = self._call("PUT", path, json=[{"id": i} for i in now.values()])
        return ok({"tags": [t.get("name") for t in done or []]})

    def _variables(self) -> List[Dict[str, Any]]:
        return self._pages("/variables", 1000)[0]

    def list_variables(self) -> Result:
        rows = [
            compact(
                {
                    "name": v.get("key"),
                    "value": v.get("value"),
                    "project": (v.get("project") or {}).get("name"),
                }
            )
            for v in self._variables()
        ]
        return ok({"variables": rows})

    def set_variable(
        self, name: str, value: str, project: Optional[str] = None
    ) -> Result:
        """Changes the variable, or makes it."""
        place = self._project(project) if project else None
        body = clean({"key": name, "projectId": place})
        body["value"] = str(value)
        for old in self._variables():
            if old.get("key") == name and (old.get("project") or {}).get("id") == place:
                self._call("PUT", f"/variables/{seg(old['id'])}", json=body)
                break
        else:
            self._call("POST", "/variables", json=body)
        return ok({"name": name, "value": str(value)})

    def delete_variable(self, name: str) -> Result:
        found = self._one(self._variables(), text(name), "variable")
        self._call("DELETE", f"/variables/{seg(found['id'])}")
        return ok({"deleted": found.get("key")})

    # ── credentials: never their secrets ─────────────────────────────

    def list_credentials(self) -> Result:
        rows, _more = self._pages("/credentials", 1000)
        keep = ("id", "name", "type", "updatedAt")
        add = f"{self._load().url}/home/credentials"
        return ok({"credentials": [pick(c, *keep) for c in rows], "add_one": add})

    def test_credential(self, credential_id: str) -> Result:
        path = f"/credentials/{seg(credential_id)}/test"
        done = self._call("POST", path, safe=True)
        works = str(done.get("status")).upper() == "OK"
        return ok({"id": credential_id, "works": works, "message": done.get("message")})

    def delete_credential(self, credential_id: str) -> Result:
        self._call("DELETE", f"/credentials/{seg(credential_id)}")
        return ok({"deleted": credential_id})

    # ── projects and folders ─────────────────────────────────────────

    def list_projects(self) -> Result:
        rows, _more = self._pages("/projects", 1000)
        keep = ("id", "name", "type", "description")
        return ok({"projects": [pick(p, *keep) for p in rows]})

    def create_project(self, name: str) -> Result:
        made = self._call("POST", "/projects", json={"name": name})
        # Older servers answer with nothing.
        return ok(pick(made, "id", "name") or {"name": name})

    def rename_project(self, project: str, name: str) -> Result:
        found = self._project(project)
        self._call("PUT", f"/projects/{seg(found)}", json={"name": name})
        return ok({"id": found, "name": name})

    def delete_project(self, project: str) -> Result:
        found = self._project(project)
        self._call("DELETE", f"/projects/{seg(found)}")
        return ok({"deleted": found})

    def _folders(self, project_id: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        path = f"/projects/{seg(project_id)}/folders"
        while True:
            query = {"take": "100", "skip": str(len(rows)), "sortBy": "name:asc"}
            body = self._call("GET", path, params=query)
            part = body.get("data") or []
            rows += part
            if len(part) < 100 or len(rows) >= int(body.get("count") or 0):
                return rows

    def list_folders(self, project: str) -> Result:
        rows = []
        for one in self._folders(self._place(project)):
            above = (one.get("parentFolder") or {}).get("name")
            keep = pick(one, "id", "name", "workflowCount", "subFolderCount")
            rows.append(compact({**keep, "inside": above}))
        return ok({"folders": rows})

    def _folder(self, project_id: str, folder: str) -> str:
        rows = self._folders(project_id)
        return str(self._one(rows, text(folder), "folder")["id"])

    def create_folder(
        self, project: str, name: str, inside: Optional[str] = None
    ) -> Result:
        place = self._place(project)
        above = self._folder(place, inside) if inside else None
        body = clean({"name": name, "parentFolderId": above})
        made = self._call("POST", f"/projects/{seg(place)}/folders", json=body)
        return ok(pick(made, "id", "name"))

    def delete_folder(
        self, project: str, folder: str, move_to: Optional[str] = None
    ) -> Result:
        """Without ``move_to`` its workflows are archived."""
        place = self._place(project)
        found = self._folder(place, folder)
        params = {
            "transferToFolderId": self._folder(place, move_to) if move_to else None
        }
        path = f"/projects/{seg(place)}/folders/{seg(found)}"
        self._call("DELETE", path, params=params)
        return ok({"deleted": found})

    def move_workflow(
        self, workflow: str, project: str, folder: Optional[str] = None
    ) -> Result:
        """To a project, and to a folder of it."""
        found, place = self._workflow(workflow), self._place(project)
        inside = self._folder(place, folder) if folder else None
        now = self._read(found)
        there = any(s.get("projectId") == place for s in now.get("shared") or [])
        if not there and place != "personal":
            path = f"/workflows/{seg(found)}/transfer"
            self._call("PUT", path, json={"destinationProjectId": place})
        if inside:
            body = {**writable(now), "parentFolderId": inside}
            # Only the place changes: do not put a draft live by the way.
            query = {"publishIfActive": "false"}
            self._call("PUT", f"/workflows/{seg(found)}", params=query, json=body)
        return ok(clean({"id": found, "project_id": place, "folder_id": inside}))

    # ── data tables ──────────────────────────────────────────────────

    def _tables(self) -> List[Dict[str, Any]]:
        return self._pages("/data-tables", 1000)[0]

    def _table(self, table: str) -> Dict[str, Any]:
        return self._one(self._tables(), text(table), "data table")

    @staticmethod
    def _lean_table(table: Dict[str, Any]) -> Dict[str, Any]:
        columns = {c.get("name"): c.get("type") for c in table.get("columns") or []}
        return {**pick(table, "id", "name", "sizeBytes"), "columns": columns}

    def list_tables(self) -> Result:
        return ok({"tables": [self._lean_table(t) for t in self._tables()]})

    def create_table(
        self, name: str, columns: Dict[str, str], project: Optional[str] = None
    ) -> Result:
        """``columns``: name to string, number, boolean or date."""
        body = {
            "name": name,
            "columns": [{"name": n, "type": kind} for n, kind in columns.items()],
        }
        if project:
            body["projectId"] = self._project(project)
        return ok(self._lean_table(self._call("POST", "/data-tables", json=body)))

    def update_table(
        self,
        table: str,
        name: Optional[str] = None,
        add_columns: Optional[Dict[str, str]] = None,
    ) -> Result:
        if not name and not add_columns:
            raise ValueError("Give a new name, or columns to add.")
        path = f"/data-tables/{seg(self._table(table)['id'])}"
        if name:
            self._call("PATCH", path, json={"name": name})
        for column, kind in (add_columns or {}).items():
            self._call("POST", f"{path}/columns", json={"name": column, "type": kind})
        return ok(self._lean_table(self._call("GET", path)))

    def delete_table(self, table: str) -> Result:
        found = self._table(table)
        self._call("DELETE", f"/data-tables/{seg(found['id'])}")
        return ok({"deleted": found["id"], "name": found.get("name")})

    def list_rows(
        self,
        table: str,
        where: Optional[Dict[str, Any]] = None,
        words: Optional[str] = None,
        sort: Optional[str] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
    ) -> Result:
        path = f"/data-tables/{seg(self._table(table)['id'])}/rows"
        params = {
            "filter": json.dumps(filter_of(where)) if where else None,
            "search": words,
            "sortBy": sort,
            "cursor": cursor,
        }
        rows, more = self._pages(path, within(limit, 1000), **params)
        return ok(clean({"rows": rows, "next": more}))

    def add_rows(self, table: str, rows: List[Dict[str, Any]]) -> Result:
        path = f"/data-tables/{seg(self._table(table)['id'])}/rows"
        added = 0
        for start in range(0, len(rows), 500):
            part = rows[start : start + 500]
            self._call("POST", path, json={"data": part, "returnType": "count"})
            added += len(part)
        return ok({"added": added})

    def update_rows(
        self,
        table: str,
        where: Dict[str, Any],
        data: Dict[str, Any],
        or_add: bool = False,
    ) -> Result:
        """``or_add`` makes a new row when none matches."""
        if not where:
            raise ValueError("where is empty. It says which rows change.")
        path = f"/data-tables/{seg(self._table(table)['id'])}/rows"
        body = {"filter": filter_of(where), "data": data, "returnData": True}
        if or_add:
            done = self._call("POST", f"{path}/upsert", json=body)
        else:
            done = self._call("PATCH", f"{path}/update", json=body)
        rows = done if isinstance(done, list) else []
        return ok({"changed": len(rows), "rows": rows[:20]})

    def delete_rows(
        self,
        table: str,
        where: Optional[Dict[str, Any]] = None,
        all_of_them: bool = False,
    ) -> Result:
        if bool(where) == bool(all_of_them):
            raise ValueError("Give where, or set all_of_them to true.")
        path = f"/data-tables/{seg(self._table(table)['id'])}/rows"
        if all_of_them:
            done = self._call("DELETE", f"{path}/clear")
            return ok({"deleted": done.get("deletedCount", "all")})
        params = {"filter": json.dumps(filter_of(where or {})), "returnData": "true"}
        rows = self._call("DELETE", f"{path}/delete", params=params)
        return ok({"deleted": len(rows) if isinstance(rows, list) else "done"})

    # ── AI agents ────────────────────────────────────────────────────

    def list_ai_agents(self) -> Result:
        rows, _more = self._pages("/agents", 1000)
        found = [
            {**pick(a, "id", "name"), "published": bool(a.get("activeVersionId"))}
            for a in rows
            if not a.get("isArchived")
        ]
        return ok({"agents": found})

    def ask_ai_agent(
        self, agent_id: str, message: str, session: Optional[str] = None
    ) -> Result:
        path = f"/agents/{seg(agent_id)}/run"
        body = clean({"message": message, "sessionId": session})
        done = self._call("POST", path, json=body, timeout=RUN_TIMEOUT)
        if done.get("status") == "error":
            raise ValueError(
                f"The agent failed: {done.get('error') or 'no reason given'}"
            )
        return ok(
            compact(
                {
                    "answer": done.get("response"),
                    "session": done.get("sessionId"),
                    "status": done.get("status"),
                }
            )
        )

    def list_ai_agent_runs(self, agent_id: str, limit: int = 20) -> Result:
        path = f"/agents/{seg(agent_id)}/executions"
        rows, _more = self._pages(path, within(limit, MOST))
        keep = (
            "executionId",
            "sessionId",
            "status",
            "source",
            "startedAt",
            "stoppedAt",
        )
        return ok({"runs": [pick(r, *keep) for r in rows]})
