"""Vercel client: projects, deployments, variables, domains, firewall, traffic.

One account = one Vercel access token working in one team. Every request
names the team explicitly (``teamId``), so results never depend on which team
the user last opened. Every method returns ``{ok, result}`` or
``{error, details}``.

A 429 is retried for every method (Vercel refused the request); a 5xx is
retried for reads only.
"""

from __future__ import annotations

import base64
import json as jsonlib
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from ._files import collect

logger = get_logger(__name__)

API = "https://api.vercel.com"
TIMEOUT = 60.0
UPLOAD_TIMEOUT = 300.0
MAX_WAIT = 900
_ATTEMPTS = 4
_UPLOADS = 8
ENVIRONMENTS = ("production", "preview", "development")

# readyState values after which a deployment no longer changes by itself.
_SETTLED = {"READY", "ERROR", "CANCELED", "BLOCKED", "DELETED"}


@dataclass
class VercelCredential:
    access_token: str = ""
    user_id: str = ""
    username: str = ""
    email: str = ""
    # The team every request works in unless an action names another.
    team_id: str = ""
    team_name: str = ""


VERCEL = IntegrationSpec(
    name="vercel",
    platform_id="vercel",
    cred_class=VercelCredential,
    cred_file="vercel.json",
)


# ── helpers ─────────────────────────────────────────────────────────────


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def fail(message: str, details: Any = None) -> Result:
    return {"error": message, "details": details}


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def compact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != {} and v != []}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def seg(value: Any) -> str:
    return quote(str(value).strip(), safe="")


def pick(source: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    return compact({k: source.get(k) for k in keys})


def host_of(value: str) -> str:
    """A deployment URL as the API takes it: the hostname only."""
    text = str(value or "").strip()
    if "://" in text:
        text = text.split("://", 1)[1]
    return text.split("/", 1)[0]


def next_page(body: Dict[str, Any]) -> Optional[Any]:
    return (body.get("pagination") or {}).get("next")


def describe_error(status: int, body: Any) -> str:
    """Vercel's own message: ``{"error": {code, message, ...}}``."""
    error = body.get("error") if isinstance(body, dict) else None
    error = error if isinstance(error, dict) else {}
    message = str(error.get("message") or "").strip().rstrip(".")
    if error.get("invalidToken") or error.get("missingToken") or status == 401:
        return (
            "Vercel does not accept the access token any more. Create a new one "
            "and reconnect Vercel in Settings."
        )
    message = message or f"Vercel returned HTTP {status}"
    if status == 403:
        return (
            f"{message}. The token may be limited to another team, or the user's "
            "role in this team does not allow it."
        )
    if status == 404:
        return f"{message}. Check the name, and the team it belongs to."
    return message


def lean_project(project: Dict[str, Any]) -> Dict[str, Any]:
    link = project.get("link") or {}
    production = (project.get("targets") or {}).get("production") or {}
    repo = "/".join(p for p in (link.get("org"), link.get("repo")) if p)
    return compact(
        {
            "id": project.get("id"),
            "name": project.get("name"),
            "framework": project.get("framework"),
            "node_version": project.get("nodeVersion"),
            "repository": repo,
            "production_branch": link.get("productionBranch"),
            "production_deployment": production.get("id"),
            "production_domains": production.get("alias"),
            "paused": project.get("paused"),
            "updated_at": project.get("updatedAt"),
        }
    )


def lean_deployment(deployment: Dict[str, Any]) -> Dict[str, Any]:
    meta = deployment.get("meta") or {}
    creator = deployment.get("creator") or {}
    url = deployment.get("url")

    def git(field: str) -> Optional[str]:
        return next(
            (
                meta[f"{host}{field}"]
                for host in ("github", "gitlab", "bitbucket")
                if meta.get(f"{host}{field}")
            ),
            None,
        )

    return compact(
        {
            "id": deployment.get("id") or deployment.get("uid"),
            "project": deployment.get("name"),
            "url": f"https://{url}" if url else None,
            "state": deployment.get("readyState") or deployment.get("state"),
            "environment": deployment.get("target") or "preview",
            "created_at": deployment.get("createdAt") or deployment.get("created"),
            "ready_at": deployment.get("ready"),
            "domains": deployment.get("alias"),
            "branch": git("CommitRef"),
            "commit": git("CommitSha"),
            "commit_message": git("CommitMessage"),
            "created_by": creator.get("username") or creator.get("email"),
            "error": deployment.get("errorMessage"),
            "inspector_url": deployment.get("inspectorUrl"),
        }
    )


def lean_env(variable: Dict[str, Any]) -> Dict[str, Any]:
    """A variable without its value: the list returns it encrypted."""
    target = variable.get("target")
    return compact(
        {
            "id": variable.get("id"),
            "key": variable.get("key"),
            "environments": [target] if isinstance(target, str) else target,
            "type": variable.get("type"),
            "git_branch": variable.get("gitBranch"),
            "projects": variable.get("projectId"),
            "comment": variable.get("comment"),
            "updated_at": variable.get("updatedAt"),
        }
    )


@register_client
class VercelClient(BasePlatformClient):
    spec = VERCEL
    PLATFORM_ID = VERCEL.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[VercelCredential] = None

    # ── credential plumbing ──────────────────────────────────────────

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        known = VercelCredential.__dataclass_fields__
        self._cred = VercelCredential(
            **{k: v for k, v in credential.items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> VercelCredential:
        if self._cred is None:
            raise RuntimeError("client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Vercel has no messages.")

    # ── transport ────────────────────────────────────────────────────

    def _team(self, team: Optional[str]) -> Dict[str, Any]:
        """The team query: an id, or the slug from the dashboard address."""
        chosen = (team or self._load().team_id or "").strip()
        if not chosen:
            return {}
        return {"teamId" if chosen.startswith("team_") else "slug": chosen}

    def _call(
        self,
        method: str,
        path: str,
        *,
        team: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        content: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        scoped: bool = True,
        timeout: float = TIMEOUT,
    ) -> Result:
        """One API call. ``scoped=False`` leaves the team out, for the calls
        about the user."""
        query = {**(self._team(team) if scoped else {}), **clean(params or {})}
        sent = {"Authorization": f"Bearer {self._load().access_token}"}
        sent.update(headers or {})
        for attempt in range(_ATTEMPTS):
            last = attempt == _ATTEMPTS - 1
            try:
                response = httpx.request(
                    method,
                    f"{API}{path}",
                    params=query,
                    json=json,
                    content=content,
                    headers=sent,
                    timeout=timeout,
                )
            except httpx.TimeoutException:
                return fail("Vercel did not answer in time.")
            except httpx.HTTPError as e:
                return fail(f"Could not reach Vercel: {e}")
            status = response.status_code
            if not last and (status == 429 or (status >= 500 and method == "GET")):
                time.sleep(self._pause(response, attempt))
                continue
            try:
                body: Any = response.json() if response.content else {}
            except ValueError:
                body = response.text
            if status >= 400:
                return fail(describe_error(status, body), body)
            return ok(body)
        return fail("Vercel is busy. Try again in a minute.")

    @staticmethod
    def _pause(response: httpx.Response, attempt: int) -> float:
        """Until the rate limit resets (epoch seconds), else a short back-off."""
        try:
            wait = float(response.headers.get("x-ratelimit-reset") or 0) - time.time()
        except ValueError:
            wait = 0.0
        return min(max(wait, 1.0 * 2**attempt), 30.0)

    @staticmethod
    def _limit(limit: int, most: int = 100) -> int:
        return min(max(int(limit), 1), most)

    # ── projects ─────────────────────────────────────────────────────

    def list_projects(
        self,
        search: Optional[str] = None,
        repository_url: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v10/projects",
            team=team,
            params={
                "search": search,
                "repoUrl": repository_url,
                "limit": self._limit(limit),
                "from": page,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = body if isinstance(body, list) else body.get("projects") or []
        more = None if isinstance(body, list) else next_page(body)
        return ok(clean({"projects": [lean_project(p) for p in rows], "next": more}))

    def _project(self, project: str, team: Optional[str]) -> Result:
        return self._call("GET", f"/v9/projects/{seg(project)}", team=team)

    def get_project(self, project: str, team: Optional[str] = None) -> Result:
        result = self._project(project, team)
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            {
                **lean_project(body),
                **pick(
                    body,
                    "buildCommand",
                    "installCommand",
                    "outputDirectory",
                    "rootDirectory",
                    "devCommand",
                    "serverlessFunctionRegion",
                    "ssoProtection",
                    "passwordProtection",
                    "previewDeploymentsDisabled",
                ),
            }
        )

    @staticmethod
    def _project_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
        names = {
            "framework": "framework",
            "build_command": "buildCommand",
            "install_command": "installCommand",
            "output_directory": "outputDirectory",
            "root_directory": "rootDirectory",
        }
        return {
            names[k]: v for k, v in settings.items() if k in names and v is not None
        }

    def create_project(
        self,
        name: str,
        framework: Optional[str] = None,
        repository: Optional[str] = None,
        repository_host: str = "github",
        build_command: Optional[str] = None,
        install_command: Optional[str] = None,
        output_directory: Optional[str] = None,
        root_directory: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = {
            "name": name,
            **self._project_settings(
                {
                    "framework": framework,
                    "build_command": build_command,
                    "install_command": install_command,
                    "output_directory": output_directory,
                    "root_directory": root_directory,
                }
            ),
        }
        if repository:
            body["gitRepository"] = {"type": repository_host, "repo": repository}
        result = self._call("POST", "/v11/projects", team=team, json=body)
        return result if "error" in result else ok(lean_project(result["result"]))

    def update_project(
        self,
        project: str,
        name: Optional[str] = None,
        framework: Optional[str] = None,
        node_version: Optional[str] = None,
        build_command: Optional[str] = None,
        install_command: Optional[str] = None,
        output_directory: Optional[str] = None,
        root_directory: Optional[str] = None,
        settings: Optional[Dict[str, Any]] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = {
            **(settings or {}),
            **self._project_settings(
                {
                    "framework": framework,
                    "build_command": build_command,
                    "install_command": install_command,
                    "output_directory": output_directory,
                    "root_directory": root_directory,
                }
            ),
            **clean({"name": name, "nodeVersion": node_version}),
        }
        if not body:
            return fail("Give at least one setting to change.")
        result = self._call(
            "PATCH", f"/v9/projects/{seg(project)}", team=team, json=body
        )
        return result if "error" in result else ok(lean_project(result["result"]))

    def delete_project(self, project: str, team: Optional[str] = None) -> Result:
        result = self._call("DELETE", f"/v9/projects/{seg(project)}", team=team)
        return result if "error" in result else ok({"deleted": project})

    def set_project_paused(
        self, project: str, paused: bool, team: Optional[str] = None
    ) -> Result:
        found = self._project(project, team)
        if "error" in found:
            return found
        step = "pause" if paused else "unpause"
        result = self._call(
            "POST", f"/v1/projects/{seg(found['result']['id'])}/{step}", team=team
        )
        return (
            result if "error" in result else ok({"project": project, "paused": paused})
        )

    def purge_cache(
        self,
        project: str,
        tags: List[str],
        environment: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        if not tags:
            return fail("tags is required: the cache tags to refresh.")
        result = self._call(
            "POST",
            "/v1/edge-cache/invalidate-by-tags",
            team=team,
            params={"projectIdOrName": project},
            json=clean({"tags": list(tags), "target": environment}),
        )
        return result if "error" in result else ok({"refreshed_tags": list(tags)})

    # ── deployments ──────────────────────────────────────────────────

    def list_deployments(
        self,
        project: Optional[str] = None,
        environment: Optional[str] = None,
        state: Optional[str] = None,
        branch: Optional[str] = None,
        commit: Optional[str] = None,
        limit: int = 20,
        page: Optional[int] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v7/deployments",
            team=team,
            params={
                "projectId": project,
                "target": environment,
                "state": state.upper() if state else None,
                "branch": branch,
                "sha": commit,
                "limit": self._limit(limit),
                "until": page,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = [lean_deployment(d) for d in body.get("deployments") or []]
        return ok(clean({"deployments": rows, "next": next_page(body)}))

    def _deployment(self, deployment: str, team: Optional[str]) -> Result:
        return self._call(
            "GET", f"/v13/deployments/{seg(host_of(deployment))}", team=team
        )

    def get_deployment(
        self, deployment: str, wait_seconds: int = 0, team: Optional[str] = None
    ) -> Result:
        """The deployment, after waiting for its build when asked. A failed
        one comes with the end of its build log."""
        deadline = time.monotonic() + min(max(int(wait_seconds or 0), 0), MAX_WAIT)
        while True:
            result = self._deployment(deployment, team)
            if "error" in result:
                return result
            state = result["result"].get("readyState")
            if state in _SETTLED or time.monotonic() + 5 > deadline:
                break
            time.sleep(5)
        out = lean_deployment(result["result"])
        if state == "ERROR":
            logs = self.get_build_logs(out["id"], lines=30, team=team)
            if "error" not in logs:
                out["build_log_end"] = logs["result"]["log"]
        elif state not in _SETTLED and wait_seconds:
            out["note"] = "Still building. Check again with wait_seconds."
        return ok(out)

    def _upload(self, item: Any, team: Optional[str]) -> Result:
        return self._call(
            "POST",
            "/v2/files",
            team=team,
            content=item.path.read_bytes(),
            headers={
                "Content-Type": "application/octet-stream",
                "x-vercel-digest": item.sha,
            },
            timeout=UPLOAD_TIMEOUT,
        )

    def deploy_folder(
        self,
        folder: str,
        project: str,
        production: bool = False,
        framework: Optional[str] = None,
        build_command: Optional[str] = None,
        install_command: Optional[str] = None,
        output_directory: Optional[str] = None,
        root_directory: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """Deploy a local folder. Vercel answers which file contents it does
        not have yet, so an unchanged file is never sent twice."""
        chosen = collect(folder)
        settings = self._project_settings(
            {
                "framework": framework,
                "build_command": build_command,
                "install_command": install_command,
                "output_directory": output_directory,
                "root_directory": root_directory,
            }
        )
        body = clean(
            {
                "name": project,
                "project": project,
                "target": "production" if production else None,
                "files": [
                    {"file": f.name, "sha": f.sha, "size": f.size} for f in chosen.files
                ],
                "projectSettings": settings or None,
            }
        )
        params = {"skipAutoDetectionConfirmation": "1"}

        def create() -> Result:
            return self._call(
                "POST",
                "/v13/deployments",
                team=team,
                params=params,
                json=body,
                timeout=UPLOAD_TIMEOUT,
            )

        result = create()
        uploaded = 0
        missing = self._missing_files(result)
        if missing:
            by_sha = {f.sha: f for f in chosen.files}
            wanted = [by_sha[sha] for sha in missing if sha in by_sha]
            with ThreadPoolExecutor(max_workers=_UPLOADS) as pool:
                for sent in pool.map(lambda f: self._upload(f, team), wanted):
                    if "error" in sent:
                        return fail(f"Upload failed: {sent['error']}", sent["details"])
            uploaded = len(wanted)
            result = create()
        if "error" in result:
            return self._explain_missing_project(result, project)
        out = lean_deployment(result["result"])
        out["files"] = len(chosen.files)
        out["uploaded"] = uploaded
        if chosen.env_files:
            out["left_out_env_files"] = chosen.env_files
            out["env_note"] = (
                "The .env files were not uploaded. Set their variables with "
                "set_vercel_env, then deploy again if the build needs them."
            )
        return ok(out)

    @staticmethod
    def _missing_files(result: Result) -> List[str]:
        details = result.get("details")
        error = details.get("error") if isinstance(details, dict) else None
        if not isinstance(error, dict) or error.get("code") != "missing_files":
            return []
        return list(dict.fromkeys(error.get("missing") or details.get("missing") or []))

    @staticmethod
    def _explain_missing_project(result: Result, project: str) -> Result:
        details = result.get("details")
        error = details.get("error") if isinstance(details, dict) else None
        if isinstance(error, dict) and error.get("code") == "project_not_found":
            return fail(
                f"There is no project named {project}. Create it with "
                "create_vercel_project, then deploy again.",
                details,
            )
        return result

    def deploy_branch(
        self,
        project: str,
        branch: str,
        commit: Optional[str] = None,
        production: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        """Deploy a branch or commit of the repository linked to the project."""
        found = self._project(project, team)
        if "error" in found:
            return found
        link = found["result"].get("link") or {}
        host = link.get("type")
        if not host:
            return fail(
                f"{project} is not connected to a Git repository. Deploy its folder "
                "with deploy_vercel_folder."
            )
        source: Dict[str, Any] = {"type": host, "ref": branch, "sha": commit}
        if host == "gitlab":
            source["projectId"] = link.get("projectId")
        elif host == "bitbucket":
            source["repoUuid"] = link.get("uuid")
            source["workspaceUuid"] = link.get("workspaceUuid")
        else:
            source["repoId"] = link.get("repoId")
        result = self._call(
            "POST",
            "/v13/deployments",
            team=team,
            json=clean(
                {
                    "name": found["result"]["name"],
                    "project": found["result"]["id"],
                    "target": "production" if production else None,
                    "gitSource": clean(source),
                }
            ),
        )
        return result if "error" in result else ok(lean_deployment(result["result"]))

    def redeploy(
        self,
        deployment: str,
        production: Optional[bool] = None,
        latest_commit: Optional[bool] = None,
        team: Optional[str] = None,
    ) -> Result:
        """Build a deployment again, in the same environment unless asked."""
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        original = found["result"]
        if production is None:
            target = original.get("target")
        else:
            target = "production" if production else None
        result = self._call(
            "POST",
            "/v13/deployments",
            team=team,
            json=clean(
                {
                    "name": original.get("name"),
                    "deploymentId": original.get("id"),
                    "target": target,
                    "withLatestCommit": latest_commit or None,
                }
            ),
        )
        return result if "error" in result else ok(lean_deployment(result["result"]))

    def promote(self, deployment: str, team: Optional[str] = None) -> Result:
        """Put a deployment live. A production build takes over at once; a
        preview is built again with the production variables, as Vercel does."""
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        body = found["result"]
        if body.get("target") != "production":
            built = self.redeploy(body["id"], production=True, team=team)
            if "error" not in built:
                built["result"]["note"] = (
                    "This was a preview, so Vercel is building it for production. "
                    "It goes live when the build is READY."
                )
            return built
        project_id = body.get("projectId") or (body.get("project") or {}).get("id")
        result = self._call(
            "POST",
            f"/v10/projects/{seg(project_id)}/promote/{seg(body['id'])}",
            team=team,
        )
        return result if "error" in result else ok({"promoted": lean_deployment(body)})

    def rollback(
        self,
        project: str,
        deployment: Optional[str] = None,
        reason: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """Point production at an earlier production deployment: the given
        one, or the one before the current."""
        found = self._project(project, team)
        if "error" in found:
            return found
        project_id = found["result"]["id"]
        if deployment:
            target = self._deployment(deployment, team)
            if "error" in target:
                return target
            chosen = lean_deployment(target["result"])
        else:
            production = (found["result"].get("targets") or {}).get("production") or {}
            listed = self._call(
                "GET",
                "/v7/deployments",
                team=team,
                params={
                    "projectId": project_id,
                    "target": "production",
                    "state": "READY",
                    "rollbackCandidate": "true",
                    "limit": 20,
                },
            )
            if "error" in listed:
                return listed
            current = production.get("id")
            since = production.get("createdAt") or float("inf")
            earlier = [
                d
                for d in map(lean_deployment, listed["result"].get("deployments") or [])
                if d.get("id") != current and (d.get("created_at") or 0) < since
            ]
            if not earlier:
                return fail(f"{project} has no earlier production deployment to use.")
            chosen = earlier[0]
        result = self._call(
            "POST",
            f"/v1/projects/{seg(project_id)}/rollback/{seg(chosen['id'])}",
            team=team,
            params={"description": reason},
        )
        return result if "error" in result else ok({"rolled_back_to": chosen})

    def cancel_deployment(self, deployment: str, team: Optional[str] = None) -> Result:
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        result = self._call(
            "PATCH", f"/v12/deployments/{seg(found['result']['id'])}/cancel", team=team
        )
        return result if "error" in result else ok(lean_deployment(result["result"]))

    def delete_deployment(self, deployment: str, team: Optional[str] = None) -> Result:
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        deployment_id = found["result"]["id"]
        result = self._call(
            "DELETE", f"/v13/deployments/{seg(deployment_id)}", team=team
        )
        return result if "error" in result else ok({"deleted": deployment_id})

    def get_build_logs(
        self,
        deployment: str,
        lines: int = 100,
        errors_only: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            f"/v3/deployments/{seg(host_of(deployment))}/events",
            team=team,
            params={"builds": 1, "limit": -1, "direction": "forward"},
        )
        if "error" in result:
            return result
        rows = result["result"] if isinstance(result["result"], list) else []
        text = []
        for row in rows:
            kind = row.get("type")
            if kind not in ("command", "stdout", "stderr", "exit", "fatal"):
                continue
            if errors_only and kind not in ("stderr", "fatal"):
                continue
            line = str((row.get("payload") or row).get("text") or "").rstrip()
            if line:
                text.append(line)
        keep = max(int(lines), 1)
        return ok({"log": "\n".join(text[-keep:]), "total_lines": len(text)})

    def get_runtime_logs(
        self, deployment: str, seconds: int = 15, team: Optional[str] = None
    ) -> Result:
        """Watch live logs for a while. The stream has no end of its own, so
        a quiet stream ends when the time is up."""
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        body = found["result"]
        project_id = body.get("projectId") or (body.get("project") or {}).get("id")
        url = (
            f"{API}/v1/projects/{seg(project_id)}/deployments/{seg(body['id'])}"
            "/runtime-logs"
        )
        span = min(max(int(seconds), 5), 60)
        deadline = time.monotonic() + span
        rows: List[Dict[str, Any]] = []
        try:
            with httpx.stream(
                "GET",
                url,
                params=self._team(team),
                headers={"Authorization": f"Bearer {self._load().access_token}"},
                timeout=httpx.Timeout(TIMEOUT, read=float(span)),
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    try:
                        error = response.json()
                    except ValueError:
                        error = response.text
                    return fail(describe_error(response.status_code, error), error)
                for line in response.iter_lines():
                    if line.strip():
                        try:
                            rows.append(jsonlib.loads(line))
                        except ValueError:
                            continue
                    if time.monotonic() > deadline or len(rows) >= 500:
                        break
        except httpx.ReadTimeout:
            pass
        except httpx.HTTPError as e:
            return fail(f"Could not read the logs: {e}")
        entries = [
            compact(
                {
                    "level": r.get("level"),
                    "request": " ".join(
                        str(p)
                        for p in (r.get("requestMethod"), r.get("requestPath"))
                        if p
                    ),
                    "status": r.get("responseStatusCode"),
                    "source": r.get("source"),
                    "message": r.get("message"),
                }
            )
            for r in rows
            if r.get("source") != "delimiter"
        ]
        return ok({"watched_seconds": span, "entries": entries})

    def list_deployment_files(
        self, deployment: str, team: Optional[str] = None
    ) -> Result:
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        result = self._call(
            "GET", f"/v6/deployments/{seg(found['result']['id'])}/files", team=team
        )
        if "error" in result:
            return result
        rows: List[Dict[str, Any]] = []

        def walk(nodes: List[Dict[str, Any]], prefix: str) -> None:
            for node in nodes or []:
                path = f"{prefix}{node.get('name')}"
                if node.get("type") == "directory":
                    walk(node.get("children") or [], f"{path}/")
                else:
                    rows.append(clean({"path": path, "file_id": node.get("uid")}))

        walk(result["result"] if isinstance(result["result"], list) else [], "")
        return ok({"files": rows})

    def read_deployment_file(
        self, deployment: str, path: str, team: Optional[str] = None
    ) -> Result:
        listed = self.list_deployment_files(deployment, team)
        if "error" in listed:
            return listed
        wanted = str(path or "").strip().lstrip("/")
        files = listed["result"]["files"]
        match = next(
            (f for f in files if f["path"] == wanted or f["path"] == f"src/{wanted}"),
            None,
        )
        if match is None:
            return fail(f"No file {wanted} in this deployment.")
        found = self._deployment(deployment, team)
        if "error" in found:
            return found
        result = self._call(
            "GET",
            f"/v8/deployments/{seg(found['result']['id'])}/files/"
            f"{seg(match.get('file_id') or wanted)}",
            team=team,
            params={"path": match["path"]},
        )
        if "error" in result:
            return result
        body = result["result"]
        raw = body.get("data") if isinstance(body, dict) else None
        if raw is None:
            return ok({"path": match["path"], "content": body})
        content = base64.b64decode(raw)
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            return fail(f"{match['path']} is a binary file ({len(content)} bytes).")
        return ok({"path": match["path"], "content": text})

    # ── environment variables ────────────────────────────────────────

    @staticmethod
    def _targets(environments: Optional[List[str]]) -> List[str]:
        chosen = [str(e).strip().lower() for e in environments or [] if e]
        bad = [e for e in chosen if e not in ENVIRONMENTS]
        if bad:
            raise ValueError(
                f"Unknown environment {bad[0]}. Use production, preview or development."
            )
        return chosen or ["production", "preview"]

    def list_env(
        self,
        project: str,
        git_branch: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            f"/v10/projects/{seg(project)}/env",
            team=team,
            params={"gitBranch": git_branch},
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = body if isinstance(body, list) else body.get("envs") or []
        return ok({"variables": [lean_env(v) for v in rows]})

    def _env_id(self, project: str, variable: str, team: Optional[str]) -> Result:
        """A variable by id, or by name when only one has it."""
        listed = self.list_env(project, team=team)
        if "error" in listed:
            return listed
        rows = listed["result"]["variables"]
        matches = [v for v in rows if variable in (v.get("id"), v.get("key"))]
        if len(matches) == 1:
            return ok(matches[0]["id"])
        if not matches:
            return fail(f"{project} has no variable {variable}.")
        choices = "; ".join(
            f"{v['id']} ({', '.join(v.get('environments') or [])})" for v in matches
        )
        return fail(f"Several variables are named {variable}. Use an id: {choices}")

    def set_env(
        self,
        project: str,
        variables: Dict[str, Any],
        environments: Optional[List[str]] = None,
        sensitive: bool = False,
        git_branch: Optional[str] = None,
        comment: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """Create the variables, or replace the ones that exist."""
        targets = self._targets(environments)
        if not variables:
            return fail("variables is required: {NAME: value}.")
        if git_branch and targets != ["preview"]:
            return fail("A Git branch applies to the preview environment only.")
        rows = [
            clean(
                {
                    "key": key,
                    "type": "sensitive" if sensitive else "encrypted",
                    "target": targets,
                    "gitBranch": git_branch,
                    "comment": comment,
                }
            )
            | {"value": "" if value is None else str(value)}
            for key, value in variables.items()
        ]
        result = self._call(
            "POST",
            f"/v10/projects/{seg(project)}/env",
            team=team,
            params={"upsert": "true"},
            json=rows,
        )
        if "error" in result:
            return result
        body = result["result"]
        created = body.get("created") or []
        created = created if isinstance(created, list) else [created]
        failed = [
            compact((f.get("error") or {}))
            for f in body.get("failed") or []
            if isinstance(f, dict)
        ]
        out = {
            "set": [v.get("key") for v in created],
            "environments": targets,
            "note": "Deploy again for the change to take effect.",
        }
        if failed:
            out["failed"] = failed
        return ok(out)

    def get_env_value(
        self, project: str, variable: str, team: Optional[str] = None
    ) -> Result:
        found = self._env_id(project, variable, team)
        if "error" in found:
            return found
        result = self._call(
            "GET", f"/v1/projects/{seg(project)}/env/{seg(found['result'])}", team=team
        )
        if "error" in result:
            return result
        body = result["result"]
        if body.get("type") == "sensitive":
            return fail(
                f"{body.get('key')} is sensitive: Vercel never shows its value again."
            )
        return ok({**lean_env(body), "value": body.get("value")})

    def update_env(
        self,
        project: str,
        variable: str,
        value: Optional[str] = None,
        environments: Optional[List[str]] = None,
        name: Optional[str] = None,
        comment: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = clean({"key": name, "comment": comment})
        if value is not None:
            body["value"] = str(value)
        if environments:
            body["target"] = self._targets(environments)
        if not body:
            return fail("Give value, environments, name or comment.")
        found = self._env_id(project, variable, team)
        if "error" in found:
            return found
        result = self._call(
            "PATCH",
            f"/v9/projects/{seg(project)}/env/{seg(found['result'])}",
            team=team,
            json=body,
        )
        return result if "error" in result else ok(lean_env(result["result"]))

    def delete_env(
        self, project: str, variable: str, team: Optional[str] = None
    ) -> Result:
        found = self._env_id(project, variable, team)
        if "error" in found:
            return found
        result = self._call(
            "DELETE",
            f"/v9/projects/{seg(project)}/env/{seg(found['result'])}",
            team=team,
        )
        return result if "error" in result else ok({"deleted": variable})

    def list_shared_env(
        self,
        search: Optional[str] = None,
        project_id: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/env",
            team=team,
            params={"search": search, "projectId": project_id},
        )
        if "error" in result:
            return result
        return ok(
            {"variables": [lean_env(v) for v in result["result"].get("data") or []]}
        )

    def create_shared_env(
        self,
        variables: Dict[str, Any],
        environments: Optional[List[str]] = None,
        sensitive: bool = False,
        project_ids: Optional[List[str]] = None,
        team: Optional[str] = None,
    ) -> Result:
        if not variables:
            return fail("variables is required: {NAME: value}.")
        result = self._call(
            "POST",
            "/v1/env",
            team=team,
            json=clean(
                {
                    "evs": [
                        {"key": k, "value": "" if v is None else str(v)}
                        for k, v in variables.items()
                    ],
                    "type": "sensitive" if sensitive else "encrypted",
                    "target": self._targets(environments),
                    "projectId": project_ids or None,
                }
            ),
        )
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            compact(
                {
                    "created": [lean_env(v) for v in body.get("created") or []],
                    "failed": body.get("failed"),
                }
            )
        )

    def update_shared_env(
        self,
        variable_id: str,
        value: Optional[str] = None,
        environments: Optional[List[str]] = None,
        link_project_ids: Optional[List[str]] = None,
        unlink_project_ids: Optional[List[str]] = None,
        team: Optional[str] = None,
    ) -> Result:
        change: Dict[str, Any] = {}
        if value is not None:
            change["value"] = str(value)
        if environments:
            change["target"] = self._targets(environments)
        links = clean(
            {"link": link_project_ids or None, "unlink": unlink_project_ids or None}
        )
        if links:
            change["projectIdUpdates"] = links
        if not change:
            return fail("Give value, environments or projects to link or unlink.")
        result = self._call(
            "PATCH", "/v1/env", team=team, json={"updates": {variable_id: change}}
        )
        if "error" in result:
            return result
        body = result["result"]
        if body.get("failed") and not body.get("updated"):
            return fail("Vercel did not change the variable.", body["failed"])
        return ok({"updated": [lean_env(v) for v in body.get("updated") or []]})

    def delete_shared_env(
        self, variable_ids: List[str], team: Optional[str] = None
    ) -> Result:
        return self._call(
            "DELETE", "/v1/env", team=team, json={"ids": list(variable_ids or [])}
        )

    # ── domains and DNS ──────────────────────────────────────────────

    def list_domains(
        self, limit: int = 20, page: Optional[int] = None, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "GET",
            "/v5/domains",
            team=team,
            params={"limit": self._limit(limit), "until": page},
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = [
            pick(
                d, "name", "verified", "serviceType", "expiresAt", "renew", "createdAt"
            )
            for d in body.get("domains") or []
        ]
        return ok(clean({"domains": rows, "next": next_page(body)}))

    def check_domain(self, domain: str, team: Optional[str] = None) -> Result:
        """How a domain is set up, and the DNS records it still needs."""
        result = self._call("GET", f"/v6/domains/{seg(domain)}/config", team=team)
        if "error" in result:
            return result
        body = result["result"]
        ready = not body.get("misconfigured")
        out = {"domain": domain, "configured": ready, **pick(body, "configuredBy")}
        if not ready:

            def best(rows: Any) -> Any:
                ranked = sorted(rows or [], key=lambda r: r.get("rank") or 99)
                return ranked[0].get("value") if ranked else None

            out["records_to_add"] = compact(
                {
                    "A (apex domain)": best(body.get("recommendedIPv4")),
                    "CNAME (subdomain)": best(body.get("recommendedCNAME")),
                }
            )
        return ok(out)

    def price_domain(self, domain: str, team: Optional[str] = None) -> Result:
        """Whether a domain can be bought, and for how much (US dollars)."""
        # The registrar takes a team id only, never the team's name.
        if team:
            found = self._team_id(team)
            if "error" in found:
                return found
            team = found["result"]
        base = f"/v1/registrar/domains/{seg(domain)}"
        free = self._call("GET", f"{base}/availability", team=team)
        if "error" in free:
            return free
        price = self._call("GET", f"{base}/price", team=team)
        out = {"domain": domain, "available": bool(free["result"].get("available"))}
        if "error" not in price:
            out.update(pick(price["result"], "years", "purchasePrice", "renewalPrice"))
        return ok(out)

    def add_domain(
        self, domain: str, use_vercel_dns: bool = False, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "POST",
            "/v7/domains",
            team=team,
            json={"method": "add", "name": domain, "zone": bool(use_vercel_dns)},
        )
        if "error" in result:
            return result
        return ok(
            pick(
                result["result"].get("domain") or {},
                "name",
                "verified",
                "serviceType",
                "intendedNameservers",
            )
        )

    def remove_domain(self, domain: str, team: Optional[str] = None) -> Result:
        result = self._call("DELETE", f"/v6/domains/{seg(domain)}", team=team)
        return result if "error" in result else ok({"removed": domain})

    def list_project_domains(self, project: str, team: Optional[str] = None) -> Result:
        result = self._call(
            "GET",
            f"/v9/projects/{seg(project)}/domains",
            team=team,
            params={"limit": 100},
        )
        if "error" in result:
            return result
        return ok({"domains": compact(result["result"].get("domains") or [])})

    def add_project_domain(
        self,
        project: str,
        domain: str,
        redirect_to: Optional[str] = None,
        redirect_status: Optional[int] = None,
        git_branch: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """Give a project a domain, with what is left to do at the registrar."""
        result = self._call(
            "POST",
            f"/v10/projects/{seg(project)}/domains",
            team=team,
            json=clean(
                {
                    "name": domain,
                    "redirect": redirect_to,
                    "redirectStatusCode": redirect_status,
                    "gitBranch": git_branch,
                }
            ),
        )
        if "error" in result:
            return result
        out = compact(result["result"])
        setup = self.check_domain(domain, team)
        if "error" not in setup:
            out["setup"] = setup["result"]
        return ok(out)

    def update_project_domain(
        self,
        project: str,
        domain: str,
        redirect_to: Optional[str] = None,
        redirect_status: Optional[int] = None,
        git_branch: Optional[str] = None,
        stop_redirect: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        body: Dict[str, Any] = clean(
            {
                "redirect": redirect_to,
                "redirectStatusCode": redirect_status,
                "gitBranch": git_branch,
            }
        )
        if stop_redirect:
            body.update(redirect=None, redirectStatusCode=None)
        if not body:
            return fail("Give redirect_to, git_branch or stop_redirect.")
        result = self._call(
            "PATCH",
            f"/v9/projects/{seg(project)}/domains/{seg(domain)}",
            team=team,
            json=body,
        )
        return result if "error" in result else ok(compact(result["result"]))

    def verify_project_domain(
        self, project: str, domain: str, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "POST",
            f"/v9/projects/{seg(project)}/domains/{seg(domain)}/verify",
            team=team,
        )
        return result if "error" in result else ok(compact(result["result"]))

    def remove_project_domain(
        self, project: str, domain: str, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "DELETE", f"/v9/projects/{seg(project)}/domains/{seg(domain)}", team=team
        )
        return result if "error" in result else ok({"removed": domain})

    def list_dns_records(
        self,
        domain: str,
        limit: int = 100,
        page: Optional[int] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            f"/v5/domains/{seg(domain)}/records",
            team=team,
            params={"limit": self._limit(limit), "until": page},
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = [
            pick(r, "id", "type", "name", "value", "ttl", "mxPriority", "comment")
            for r in body.get("records") or []
        ]
        return ok(clean({"records": rows, "next": next_page(body)}))

    def create_dns_record(
        self,
        domain: str,
        type: str,
        name: str = "",
        value: Optional[str] = None,
        ttl: Optional[int] = None,
        priority: Optional[int] = None,
        srv: Optional[Dict[str, Any]] = None,
        comment: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        kind = str(type or "").upper()
        body: Dict[str, Any] = {"type": kind, "name": "" if name == "@" else name or ""}
        if kind == "SRV":
            if not srv:
                return fail(
                    "An SRV record needs srv: {priority, weight, port, target}."
                )
            body["srv"] = srv
        elif not value:
            return fail(f"A {kind} record needs a value.")
        else:
            body["value"] = value
        if kind == "MX":
            body["mxPriority"] = 10 if priority is None else int(priority)
        body.update(clean({"ttl": ttl, "comment": comment}))
        result = self._call(
            "POST", f"/v2/domains/{seg(domain)}/records", team=team, json=body
        )
        return (
            result
            if "error" in result
            else ok({"id": result["result"].get("uid"), **body})
        )

    def update_dns_record(
        self,
        record_id: str,
        name: Optional[str] = None,
        value: Optional[str] = None,
        ttl: Optional[int] = None,
        priority: Optional[int] = None,
        comment: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = clean(
            {"value": value, "ttl": ttl, "mxPriority": priority, "comment": comment}
        )
        if name is not None:
            body["name"] = "" if name == "@" else name
        if not body:
            return fail("Give at least one field to change.")
        result = self._call(
            "PATCH", f"/v1/domains/records/{seg(record_id)}", team=team, json=body
        )
        return result if "error" in result else ok(compact(result["result"]))

    def delete_dns_record(
        self, domain: str, record_id: str, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "DELETE", f"/v2/domains/{seg(domain)}/records/{seg(record_id)}", team=team
        )
        return result if "error" in result else ok({"deleted": record_id})

    # ── aliases ──────────────────────────────────────────────────────

    def list_aliases(
        self,
        project_id: Optional[str] = None,
        domain: Optional[str] = None,
        limit: int = 20,
        page: Optional[int] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v4/aliases",
            team=team,
            params={
                "projectId": project_id,
                "domain": domain,
                "limit": self._limit(limit),
                "until": page,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        rows = [
            pick(
                a, "uid", "alias", "deploymentId", "projectId", "redirect", "createdAt"
            )
            for a in body.get("aliases") or []
        ]
        return ok(clean({"aliases": rows, "next": next_page(body)}))

    def assign_alias(
        self, deployment: str, alias: str, team: Optional[str] = None
    ) -> Result:
        return self._call(
            "POST",
            f"/v2/deployments/{seg(host_of(deployment))}/aliases",
            team=team,
            json={"alias": host_of(alias)},
        )

    def delete_alias(self, alias: str, team: Optional[str] = None) -> Result:
        result = self._call("DELETE", f"/v2/aliases/{seg(host_of(alias))}", team=team)
        return result if "error" in result else ok({"deleted": alias})

    # ── firewall ─────────────────────────────────────────────────────

    def get_firewall(self, project: str, team: Optional[str] = None) -> Result:
        found = self._project(project, team)
        if "error" in found:
            return found
        result = self._call(
            "GET",
            "/v1/security/firewall/config/active",
            team=team,
            params={"projectId": found["result"]["id"]},
        )
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            pick(
                body,
                "firewallEnabled",
                "ips",
                "rules",
                "managedRules",
                "crs",
                "version",
                "updatedAt",
            )
        )

    def set_attack_mode(
        self,
        project: str,
        enabled: bool,
        hours: float = 24,
        team: Optional[str] = None,
    ) -> Result:
        """Challenge every visitor while an attack lasts."""
        found = self._project(project, team)
        if "error" in found:
            return found
        body: Dict[str, Any] = {
            "projectId": found["result"]["id"],
            "attackModeEnabled": bool(enabled),
        }
        if enabled:
            until = time.time() + max(float(hours), 0.25) * 3600
            body["attackModeActiveUntil"] = int(until * 1000)
        return self._call("POST", "/v1/security/attack-mode", team=team, json=body)

    def _firewall_change(
        self, project: str, change: Dict[str, Any], team: Optional[str]
    ) -> Result:
        found = self._project(project, team)
        if "error" in found:
            return found
        return self._call(
            "PATCH",
            "/v1/security/firewall/config",
            team=team,
            params={"projectId": found["result"]["id"]},
            json=change,
        )

    def block_ip(
        self,
        project: str,
        ip: str,
        hostname: str,
        action: str = "deny",
        notes: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        change = {
            "action": "ip.insert",
            "id": None,
            "value": clean(
                {"ip": ip, "hostname": hostname, "action": action, "notes": notes}
            ),
        }
        result = self._firewall_change(project, change, team)
        return result if "error" in result else ok({"ip": ip, "action": action})

    def unblock_ip(self, project: str, ip: str, team: Optional[str] = None) -> Result:
        firewall = self.get_firewall(project, team)
        if "error" in firewall:
            return firewall
        rules = [
            r
            for r in firewall["result"].get("ips") or []
            if ip in (r.get("ip"), r.get("id"))
        ]
        if not rules:
            return fail(f"{project} has no rule for {ip}.")
        for rule in rules:
            change = {"action": "ip.remove", "id": rule["id"], "value": None}
            result = self._firewall_change(project, change, team)
            if "error" in result:
                return result
        return ok({"unblocked": ip, "rules_removed": len(rules)})

    def list_firewall_events(
        self,
        project: str,
        hours: float = 24,
        action: Optional[str] = None,
        limit: int = 100,
        team: Optional[str] = None,
    ) -> Result:
        found = self._project(project, team)
        if "error" in found:
            return found
        now = int(time.time() * 1000)
        result = self._call(
            "GET",
            "/v1/security/firewall/events",
            team=team,
            params={
                "projectId": found["result"]["id"],
                "startTimestamp": now - int(float(hours) * 3600 * 1000),
                "endTimestamp": now,
                "action": action,
                "limit": self._limit(limit, 5000),
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    # ── web analytics ────────────────────────────────────────────────

    def get_traffic(
        self,
        project: str,
        since: str,
        until: str,
        by: str = "day",
        filter: Optional[str] = None,
        limit: int = 10,
        team: Optional[str] = None,
    ) -> Result:
        return self._call(
            "GET",
            "/v1/query/web-analytics/visits/aggregate",
            team=team,
            params={
                "projectId": project,
                "by": by,
                "since": since,
                "until": until,
                "filter": filter,
                "limit": self._limit(limit),
            },
        )

    def count_visits(
        self,
        project: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
        filter: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        return self._call(
            "GET",
            "/v1/query/web-analytics/visits/count",
            team=team,
            params={
                "projectId": project,
                "since": since,
                "until": until,
                "filter": filter,
            },
        )

    def get_custom_events(
        self,
        project: str,
        since: str,
        until: str,
        by: str = "eventName",
        filter: Optional[str] = None,
        limit: int = 10,
        team: Optional[str] = None,
    ) -> Result:
        return self._call(
            "GET",
            "/v1/query/web-analytics/events/aggregate",
            team=team,
            params={
                "projectId": project,
                "by": by,
                "since": since,
                "until": until,
                "filter": filter,
                "limit": self._limit(limit),
            },
        )

    # ── global config ────────────────────────────────────────────────

    def list_configs(self, team: Optional[str] = None) -> Result:
        result = self._call("GET", "/v1/global-config", team=team)
        if "error" in result:
            return result
        rows = result["result"] if isinstance(result["result"], list) else []
        return ok(
            {"configs": [pick(c, "id", "slug", "itemCount", "updatedAt") for c in rows]}
        )

    def get_config_items(self, config_id: str, team: Optional[str] = None) -> Result:
        result = self._call(
            "GET", f"/v1/global-config/{seg(config_id)}/items", team=team
        )
        if "error" in result:
            return result
        rows = result["result"] if isinstance(result["result"], list) else []
        return ok(
            {"items": {r.get("key"): r.get("value") for r in rows if r.get("key")}}
        )

    def create_config(
        self,
        name: str,
        items: Optional[Dict[str, Any]] = None,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "POST",
            "/v1/global-config",
            team=team,
            json=clean({"slug": name, "items": items or None}),
        )
        if "error" in result:
            return result
        return ok(pick(result["result"], "id", "slug", "itemCount"))

    def update_config_items(
        self,
        config_id: str,
        set_items: Optional[Dict[str, Any]] = None,
        delete_keys: Optional[List[str]] = None,
        team: Optional[str] = None,
    ) -> Result:
        changes = [
            {"operation": "upsert", "key": k, "value": v}
            for k, v in (set_items or {}).items()
        ] + [{"operation": "delete", "key": k} for k in delete_keys or []]
        if not changes:
            return fail("Give set_items or delete_keys.")
        result = self._call(
            "PATCH",
            f"/v1/global-config/{seg(config_id)}/items",
            team=team,
            json={"items": changes},
        )
        return result if "error" in result else ok({"changed": len(changes)})

    def delete_config(self, config_id: str, team: Optional[str] = None) -> Result:
        result = self._call("DELETE", f"/v1/global-config/{seg(config_id)}", team=team)
        return result if "error" in result else ok({"deleted": config_id})

    # ── webhooks ─────────────────────────────────────────────────────

    def list_webhooks(
        self, project_id: Optional[str] = None, team: Optional[str] = None
    ) -> Result:
        result = self._call(
            "GET", "/v1/webhooks", team=team, params={"projectId": project_id}
        )
        if "error" in result:
            return result
        rows = result["result"] if isinstance(result["result"], list) else []
        return ok(
            {
                "webhooks": [
                    pick(w, "id", "url", "events", "projectIds", "createdAt")
                    for w in rows
                ]
            }
        )

    def create_webhook(
        self,
        url: str,
        events: List[str],
        project_ids: Optional[List[str]] = None,
        team: Optional[str] = None,
    ) -> Result:
        """The secret signs each delivery and is shown only once."""
        result = self._call(
            "POST",
            "/v1/webhooks",
            team=team,
            json=clean(
                {
                    "url": url,
                    "events": list(events or []),
                    "projectIds": project_ids or None,
                }
            ),
        )
        return result if "error" in result else ok(compact(result["result"]))

    def delete_webhook(self, webhook_id: str, team: Optional[str] = None) -> Result:
        result = self._call("DELETE", f"/v1/webhooks/{seg(webhook_id)}", team=team)
        return result if "error" in result else ok({"deleted": webhook_id})

    # ── account ──────────────────────────────────────────────────────

    def get_account(self) -> Result:
        result = self._call("GET", "/v2/user", scoped=False)
        if "error" in result:
            return result
        user = result["result"].get("user") or {}
        cred = self._load()
        return ok(
            compact(
                {
                    **pick(user, "id", "email", "username", "name"),
                    "team": cred.team_name,
                    "team_id": cred.team_id,
                }
            )
        )

    def list_teams(self, limit: int = 50) -> Result:
        result = self._call(
            "GET", "/v2/teams", scoped=False, params={"limit": self._limit(limit)}
        )
        if "error" in result:
            return result
        current = self._load().team_id
        rows = []
        for team in result["result"].get("teams") or []:
            row = pick(team, "id", "slug", "name")
            row["role"] = (team.get("membership") or {}).get("role")
            row["plan"] = (team.get("billing") or {}).get("plan")
            if team.get("id") == current:
                row["used_by_default"] = True
            rows.append(compact(row))
        return ok({"teams": rows})

    def _team_id(self, team: Optional[str]) -> Result:
        chosen = (team or self._load().team_id or "").strip()
        if not chosen:
            return fail("Name the team. list_vercel_teams shows them.")
        if chosen.startswith("team_"):
            return ok(chosen)
        listed = self.list_teams(limit=100)
        if "error" in listed:
            return listed
        for row in listed["result"]["teams"]:
            if chosen in (row.get("slug"), row.get("name")):
                return ok(row["id"])
        return fail(f"No team named {chosen}.")

    def list_team_members(
        self,
        search: Optional[str] = None,
        role: Optional[str] = None,
        limit: int = 50,
        team: Optional[str] = None,
    ) -> Result:
        found = self._team_id(team)
        if "error" in found:
            return found
        result = self._call(
            "GET",
            f"/v3/teams/{seg(found['result'])}/members",
            scoped=False,
            params={
                "search": search,
                "role": role.upper() if role else None,
                "limit": self._limit(limit),
            },
        )
        if "error" in result:
            return result
        rows = [
            pick(m, "uid", "name", "username", "email", "role", "confirmed")
            for m in result["result"].get("members") or []
        ]
        return ok({"members": rows})

    def list_activity(
        self,
        project_ids: Optional[List[str]] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 30,
        team: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v3/events",
            team=team,
            params={
                "projectIds": ",".join(project_ids) if project_ids else None,
                "since": since,
                "until": until,
                "limit": self._limit(limit),
            },
        )
        if "error" in result:
            return result
        rows = []
        for event in result["result"].get("events") or []:
            user = event.get("user") or {}
            rows.append(
                compact(
                    {
                        "at": event.get("createdAt"),
                        "type": event.get("type"),
                        "text": event.get("text"),
                        "by": user.get("username") or user.get("email"),
                    }
                )
            )
        return ok({"events": rows})
