"""Make client: scenarios and their runs, data stores, webhooks, connections.

One account = one Make user in one zone (a zone is a separate Make server,
such as eu1.make.com). Nearly everything belongs to a team: an action names
one, or the usual team is taken. Scenarios, teams, folders, labels, data
stores and webhooks are given by name or id.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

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

ZONES = (
    "eu1.make.com",
    "us1.make.com",
    "eu2.make.com",
    "us2.make.com",
    "eu1.make.celonis.com",
    "us1.make.celonis.com",
)
STATUS = {1: "success", 2: "warning", 3: "error"}
VARIABLE_TYPES = {"number": 1, "string": 2, "boolean": 3, "date": 4}
MOST_WAIT = 600
KEEP_TEAMS = 300.0  # seconds


@dataclass
class MakeCredential(RestCredential):
    zone: str = ""
    team_id: int = 0
    team: str = ""


MAKE = IntegrationSpec(
    name="make",
    platform_id="make",
    cred_class=MakeCredential,
    cred_file="make.json",
)


# ── values ──────────────────────────────────────────────────────────────


def zone_of(value: str) -> str:
    """``eu1.make.com`` from whatever was copied."""
    given = str(value or "").strip().lower()
    host = urlparse(given if "://" in given else f"https://{given}").hostname or ""
    if "." not in host or host in ("www.make.com", "make.com"):
        raise ValueError(
            "This is no Make zone. It is the start of the address when you are "
            "signed in, such as eu1.make.com."
        )
    return host


def moment(value: Any, end: bool = False) -> Optional[int]:
    """Milliseconds for a date or a date and time. ``end`` of a day."""
    if value in (None, ""):
        return None
    given = str(value).strip()
    try:
        when = datetime.fromisoformat(given.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"'{given}' is not a date such as 2027-01-15.") from None
    if end and len(given) == 10:
        when += timedelta(days=1)
    return int(when.astimezone(timezone.utc).timestamp() * 1000)


def json_of(value: Any, what: str) -> Any:
    """An object as it is, as JSON text, or in a local .json file."""
    if isinstance(value, (dict, list)):
        return value
    given = str(value or "").strip()
    try:
        if given[:1] in "{[" and given:
            return json.loads(given)
        return json.loads(Path(given).expanduser().read_text(encoding="utf-8"))
    except OSError as e:
        raise ValueError(f"Could not read {given}: {e.strerror or e}") from None
    except ValueError as e:
        raise ValueError(f"The {what} is no valid JSON: {e}") from None


def blueprint_of(value: Any) -> Dict[str, Any]:
    """A blueprint, also out of the answer that Make wraps it in."""
    found = json_of(value, "blueprint")
    for key in ("response", "blueprint"):
        if isinstance(found, dict) and "flow" not in found and key in found:
            found = found[key]
    if not isinstance(found, dict) or not isinstance(found.get("flow"), list):
        raise ValueError('A blueprint has a "name" and a "flow" list of modules.')
    return found


def number_in(value: Any, part: str) -> Optional[int]:
    """An id: digits, or the number after ``part`` in a link."""
    given = str(value).strip()
    if given.isdigit():
        return int(given)
    link = re.search(rf"/{part}/(\d+)", given)
    return int(link.group(1)) if link else None


def lean_scenario(row: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "id": row.get("id"),
            "name": row.get("name"),
            "active": bool(row.get("isActive", row.get("islinked"))),
            "schedule": row.get("scheduling"),
            "folder": row.get("folderPath"),
            "apps": row.get("usedPackages"),
            "next_run": row.get("nextExec"),
            "broken": row.get("isinvalid") or None,
            "incomplete_runs": row.get("dlqCount") or None,
            "changed": row.get("lastEdit"),
            "in_trash": row.get("deleted") or None,
        }
    )


def lean_run(row: Dict[str, Any]) -> Dict[str, Any]:
    status = STATUS.get(row.get("status")) or str(row.get("displayStatus") or "")
    credits = row.get("centicredits")
    return compact(
        {
            "run_id": row.get("id"),
            "scenario_id": row.get("scenarioId"),
            "scenario": row.get("scenarioName"),
            "status": status.lower(),
            "at": row.get("timestamp"),
            "seconds": round((row.get("duration") or 0) / 1000, 1),
            "operations": row.get("operations"),
            "credits": None if credits is None else int(credits) / 100,
            "started_by": row.get("authorName"),
            "error": row.get("errorMessage"),
        }
    )


@register_client
class MakeClient(RestClient):
    spec = MAKE
    PLATFORM_ID = MAKE.platform_id
    SERVICE = "Make"
    CREDENTIAL = MakeCredential
    LONGEST_PAUSE = 60.0
    HINTS = {404: "Check the id, and the team."}

    def __init__(self) -> None:
        super().__init__()
        self._kept: List[Dict[str, Any]] = []
        self._kept_at = 0.0

    def _base(self) -> str:
        return f"https://{self._load().zone}/api/v2"

    def _auth(self, token: str) -> Dict[str, str]:
        return {"Authorization": f"Token {token}"}

    def _message(self, body: Any) -> str:
        """Make says the topic in ``message`` and the reason in ``detail``."""
        if not isinstance(body, dict):
            return ""
        parts = [text(body.get("message")), text(body.get("detail"))]
        parts += [text(s.get("message")) for s in body.get("suberrors") or []]
        kept = [p.rstrip(".") for p in dict.fromkeys(parts) if p]
        return ": ".join(kept[:2]) + "".join(f"; {p}" for p in kept[2:6])

    def _problem(self, response: httpx.Response, body: Any) -> str:
        said = super()._problem(response, body)
        code = body.get("code") if isinstance(body, dict) else ""
        if code == "IM004":
            return f"{said}. It is in use: set even_if_used to true to do it anyway."
        if response.status_code == 403:
            return f"{said}. The API token or the user's role has no right to do this."
        return said

    def _busy(self, response: httpx.Response, safe: bool) -> bool:
        """IM310: the plan's operations are used up. Waiting does not help."""
        return super()._busy(response, safe) and "IM310" not in response.text

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        """Make says when the minute of the rate limit is over."""
        if response.status_code != 429:
            return super()._pause(response, attempt)
        try:
            left = float(response.headers.get("x-ratelimit-reset") or 0) - time.time()
        except ValueError:
            left = 0.0
        return max(super()._pause(response, attempt), min(left, 61.0))

    @staticmethod
    def _window(limit: Any, offset: Any, **params: Any) -> Dict[str, Any]:
        return {
            **params,
            "pg[limit]": within(limit),
            "pg[offset]": int(offset) if offset else None,
        }

    @staticmethod
    def _next(rows: List[Any], limit: Any, offset: Any) -> Optional[int]:
        return int(offset or 0) + len(rows) if len(rows) >= within(limit) else None

    # ── who and where ────────────────────────────────────────────────

    def find_zone(self, zones: Any = ZONES) -> Dict[str, Any]:
        """A token works in one zone only: ask each. Returns the user."""
        cred, seen = self._load(), None
        for zone in zones:
            cred.zone = zone
            try:
                return self._call("GET", "/users/me")["authUser"]
            except ApiError as e:
                if e.status == 403:
                    raise ValueError(
                        "The API token has too few scopes. Make one with all of them."
                    ) from None
                # A zone that cannot be reached says more than one that refuses.
                seen = e if seen is None or e.status != 401 else seen
        assert seen is not None
        raise seen

    def _teams(self) -> List[Dict[str, Any]]:
        """All teams of the user in this zone."""
        if self._kept and time.monotonic() - self._kept_at < KEEP_TEAMS:
            return self._kept
        params = {"cols[]": ["id", "name", "zone"], "pg[limit]": 100}
        found = self._call("GET", "/organizations", params=params)
        zone, teams = self._load().zone, []
        for org in found.get("organizations") or []:
            if org.get("zone") and org["zone"] != zone:
                continue
            query = {"organizationId": org["id"], "pg[limit]": 100}
            for team in self._call("GET", "/teams", params=query).get("teams") or []:
                teams.append(
                    {
                        "id": int(team["id"]),
                        "name": team.get("name"),
                        "organization_id": int(org["id"]),
                        "organization": org.get("name"),
                    }
                )
        self._kept, self._kept_at = teams, time.monotonic()
        return teams

    def _team_row(self, team: Any = None) -> Dict[str, Any]:
        given = str(team or self._load().team_id or "").strip()
        rows = self._teams()
        if not given and rows:
            return rows[0]
        for row in rows:
            names = (str(row["id"]), str(row["name"]).lower())
            if given.lower() in (
                *names,
                f"{row['organization']} / {row['name']}".lower(),
            ):
                return row
        seen = ", ".join(f"{r['organization']} / {r['name']}" for r in rows) or "none"
        raise ValueError(f"There is no team '{given}'. There are: {seen}.")

    def _team(self, team: Any = None) -> int:
        """The usual team needs no request."""
        if not team and self._load().team_id:
            return int(self._load().team_id)
        given = str(team or "").strip()
        return int(given) if given.isdigit() else self._team_row(team)["id"]

    @staticmethod
    def _one(rows: List[Dict[str, Any]], given: Any, kind: str) -> Dict[str, Any]:
        """The row with this id or name."""
        wanted = str(given).strip().lower()
        hits = [r for r in rows if wanted == str(r.get("id")).lower()]
        hits = hits or [r for r in rows if wanted == str(r.get("name")).strip().lower()]
        if len(hits) == 1:
            return hits[0]
        if hits:
            ids = ", ".join(str(r["id"]) for r in hits)
            raise ValueError(f"Several are named '{given}': {ids}. Give the id.")
        seen = ", ".join(str(r.get("name")) for r in rows[:30]) or "none"
        raise ValueError(f"There is no {kind} '{given}'. There are: {seen}.")

    def _scenario(self, scenario: Any, team: Any = None, trash: bool = False) -> int:
        found = number_in(scenario, "scenarios")
        if found:
            return found
        name = str(scenario).strip()
        params = self._window(
            100, 0, teamId=self._team(team), search=name, deleted=trash or None
        )
        rows = self._call("GET", "/scenarios", params=params).get("scenarios") or []
        return int(self._one(rows, name, "scenario")["id"])

    def get_account(self) -> Result:
        me = self._call("GET", "/users/me").get("authUser") or {}
        usual = self._load().team_id
        teams = [
            {**row, "usual": True} if row["id"] == usual else row
            for row in self._teams()
        ]
        return ok(
            {
                "user": pick(me, "id", "name", "email"),
                "zone": self._load().zone,
                "teams": teams,
            }
        )

    def get_usage(
        self,
        scenario: Optional[str] = None,
        team: Optional[str] = None,
        whole_organization: bool = False,
    ) -> Result:
        """The last 30 days."""
        if scenario:
            path = f"/scenarios/{self._scenario(scenario, team)}/usage"
        elif whole_organization:
            path = f"/organizations/{self._team_row(team)['organization_id']}/usage"
        else:
            path = f"/teams/{self._team(team)}/usage"
        days = []
        for row in self._call("GET", path).get("data") or []:
            day = {
                "date": row.get("date"),
                "operations": int(row.get("operations") or 0),
                "credits": int(row.get("centicredits") or 0) / 100,
                "bytes": int(row.get("dataTransfer") or 0),
            }
            if any(v for k, v in day.items() if k != "date"):
                days.append(day)
        total = {
            key: round(sum(d[key] for d in days), 2)
            for key in ("operations", "credits", "bytes")
        }
        return ok({"last_30_days": total, "days": days})

    # ── scenarios ────────────────────────────────────────────────────

    def list_scenarios(
        self,
        words: Optional[str] = None,
        active: Optional[bool] = None,
        folder: Optional[str] = None,
        label: Optional[str] = None,
        in_trash: bool = False,
        team: Optional[str] = None,
        limit: int = 50,
        page: int = 0,
    ) -> Result:
        where = self._team(team)
        params = self._window(
            limit,
            page,
            teamId=where,
            search=words,
            isActive=active,
            deleted=in_trash or None,
        )
        if folder:
            params["folderId"] = self._folder(folder, where)
            params["includeSubfolders"] = True
        if label:
            params["labelIds[]"] = self._labels([label], where)
        rows = self._call("GET", "/scenarios", params=params).get("scenarios") or []
        found = [lean_scenario(r) for r in rows]
        return ok(
            clean({"scenarios": found, "next_page": self._next(rows, limit, page)})
        )

    def get_scenario(self, scenario: str, team: Optional[str] = None) -> Result:
        """With the inputs it asks for, and the webhook that starts it."""
        path = f"/scenarios/{self._scenario(scenario, team)}"
        row = self._call("GET", path).get("scenario") or {}
        out = {**lean_scenario(row), "description": row.get("description")}
        asks = self._call("GET", f"{path}/interface").get("interface") or {}
        out.update(inputs=asks.get("input"), outputs=asks.get("output"))
        if row.get("hookId"):
            hook = self._call("GET", f"/hooks/{row['hookId']}").get("hook") or {}
            out["webhook"] = pick(hook, "id", "name", "url", "queueCount", "enabled")
        return ok(compact(out))

    def run_scenario(
        self,
        scenario: str,
        inputs: Optional[Dict[str, Any]] = None,
        wait_seconds: int = 120,
        team: Optional[str] = None,
    ) -> Result:
        path = f"/scenarios/{self._scenario(scenario, team)}"
        body = clean({"data": inputs or None, "responsive": False})
        run = self._call("POST", f"{path}/run", json=body)["executionId"]
        return self._result(path, run, wait_seconds)

    def _result(self, path: str, run: str, wait_seconds: int) -> Result:
        """How a run ended, waiting for it at most this long."""
        out: Dict[str, Any] = {"run_id": run, "status": "running"}
        until, pause = time.monotonic() + min(int(wait_seconds or 0), MOST_WAIT), 1.0
        while time.monotonic() < until:
            try:
                found = self._call("GET", f"{path}/executions/{seg(run)}")
            except ApiError as e:
                if e.status != 404:
                    raise
                found = {}  # Make has not noted the new run yet
            out["status"] = str(found.get("status") or "running").lower()
            if out["status"] != "running":
                out.update(outputs=found.get("outputs"), error=found.get("error"))
                if out["status"] == "paused":
                    reason = {"hitl": "a person's answer", "sleep": "a set time"}
                    waits = reason.get(found.get("interruptReason") or "", "an event")
                    out["note"] = f"The run waits for {waits}."
                    out["goes_on_at"] = found.get("resumeAt")
                return ok(compact(out))
            time.sleep(pause)
            pause = min(pause * 1.5, 10.0)
        out["note"] = "It still runs. See it later with get_make_run."
        return ok(out)

    def create_scenario(
        self,
        name: str,
        blueprint: Any,
        schedule: Optional[Dict[str, Any]] = None,
        folder: Optional[str] = None,
        description: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        design = {**blueprint_of(blueprint), "name": name}
        return self._create(design, schedule, folder, description, team)

    def _create(
        self,
        design: Dict[str, Any],
        schedule: Optional[Dict[str, Any]],
        folder: Optional[str],
        description: Optional[str],
        team: Optional[str],
        template: Optional[int] = None,
    ) -> Result:
        where = self._team(team)
        body = {
            "teamId": where,
            "blueprint": json.dumps(design),
            "scheduling": json.dumps(schedule or {"type": "on-demand"}),
            "folderId": self._folder(folder, where) if folder else None,
            "description": description,
            "basedon": template,
        }
        made = self._call(
            "POST", "/scenarios", params={"confirmed": True}, json=clean(body)
        )
        out = lean_scenario(made.get("scenario") or {})
        if not out.get("active"):
            out["note"] = "It is off. Turn it on with set_make_scenario_active."
        return ok(out)

    def update_scenario(
        self,
        scenario: str,
        name: Optional[str] = None,
        blueprint: Any = None,
        schedule: Optional[Dict[str, Any]] = None,
        team: Optional[str] = None,
    ) -> Result:
        body: Dict[str, Any] = {"name": name}
        if blueprint:
            design = blueprint_of(blueprint)
            body["blueprint"] = json.dumps(
                {**design, **({"name": name} if name else {})}
            )
        if schedule:
            body["scheduling"] = json.dumps(schedule)
        if not clean(body):
            raise ValueError("Give at least one thing to change.")
        done = self._call(
            "PATCH",
            f"/scenarios/{self._scenario(scenario, team)}",
            params={"confirmed": True},
            json=clean(body),
        )
        return ok(lean_scenario(done.get("scenario") or {}))

    def set_scenario_active(
        self, scenario: str, active: bool = True, team: Optional[str] = None
    ) -> Result:
        found = self._scenario(scenario, team)
        step = "start" if active else "stop"
        self._call("POST", f"/scenarios/{found}/{step}")
        return ok({"id": found, "active": active})

    def copy_scenario(
        self,
        scenario: str,
        name: str,
        keep_state: bool = False,
        to_team: Optional[str] = None,
        replace: Optional[Dict[str, Dict[str, Any]]] = None,
        team: Optional[str] = None,
    ) -> Result:
        """``replace`` maps old to new ids per kind when the copy goes to
        another team."""
        kinds = {
            "connections": "account",
            "keys": "key",
            "webhooks": "hook",
            "devices": "device",
            "data_structures": "udt",
            "data_stores": "datastore",
        }
        wrong = set(replace or {}) - set(kinds)
        if wrong:
            raise ValueError(f"replace knows {', '.join(kinds)}, not {wrong.pop()}.")
        target = self._team_row(to_team or team)
        body: Dict[str, Any] = {
            "name": name,
            "teamId": target["id"],
            "states": keep_state,
        }
        for kind, pairs in (replace or {}).items():
            body[kinds[kind]] = pairs
        made = self._call(
            "POST",
            f"/scenarios/{self._scenario(scenario, team)}/clone",
            params={"organizationId": target["organization_id"], "confirmed": True},
            json=body,
        )
        return ok(lean_scenario(made.get("scenario") or {}))

    def delete_scenario(self, scenario: str, team: Optional[str] = None) -> Result:
        found = self._scenario(scenario, team)
        row = self._call("GET", f"/scenarios/{found}").get("scenario") or {}
        body = {"teamId": row.get("teamId") or self._team(team), "scenarioIds": [found]}
        done = self._call("POST", "/scenarios/move-to-trash", json=body)
        for refused in done.get("rejectedScenarios") or []:
            raise ValueError(f"Make kept the scenario: {refused.get('detail')}")
        note = "It stays in the trash for 30 days: restore_make_scenario."
        return ok({"deleted": found, "name": row.get("name"), "note": note})

    def restore_scenario(self, scenario: str, team: Optional[str] = None) -> Result:
        found = self._scenario(scenario, team, trash=True)
        done = self._call("POST", f"/scenarios/{found}/restore")
        back = done.get("scenario") or {}
        out = {
            "id": found,
            "restored": True,
            "broken": back.get("containsErrors") or None,
        }
        return ok(clean(out))

    def get_blueprint(
        self,
        scenario: str,
        version: Optional[int] = None,
        save_to: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """All modules, their settings and connections."""
        found = self._scenario(scenario, team)
        path = f"/scenarios/{found}/blueprint"
        body = self._call("GET", path, params={"blueprintId": version})
        got = body.get("response") or body
        design = got.get("blueprint") or {}
        out = {"schedule": got.get("scheduling"), "version": got.get("version")}
        if save_to:
            data = json.dumps(design, ensure_ascii=False, indent=2).encode("utf-8")
            name = f"{design.get('name') or found}.blueprint.json"
            return ok(clean({**out, "file": save_file(save_to, name, data)}))
        return ok(clean({**out, "blueprint": design}))

    def list_blueprint_versions(
        self, scenario: str, team: Optional[str] = None
    ) -> Result:
        path = f"/scenarios/{self._scenario(scenario, team)}/blueprints"
        rows = self._call("GET", path).get("scenariosBlueprints") or []
        keep = ("version", "created", "draft", "versionDescription")
        return ok({"versions": [pick(r, *keep) for r in rows]})

    def check_blueprint(
        self,
        blueprint: Any,
        scenario: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """What Make would refuse, before anything is saved."""
        place = (
            f"/scenarios/v1/scenarios/{self._scenario(scenario, team)}"
            if scenario
            else f"/scenarios/v1/scenarios/teams/{self._team(team)}"
        )
        body = {"blueprint": blueprint_of(blueprint)}
        found = self._call("POST", f"{place}/blueprint/validate", json=body)
        keep = ("severity", "moduleId", "fieldName", "message", "remediation")
        findings = [pick(f, *keep) for f in found.get("findings") or []]
        return ok({"status": found.get("status"), "findings": findings})

    def set_scenario_inputs(
        self,
        scenario: str,
        inputs: List[Dict[str, Any]],
        outputs: Optional[List[Dict[str, Any]]] = None,
        team: Optional[str] = None,
    ) -> Result:
        """``inputs`` replaces the list; the outputs stay unless given."""
        path = f"/scenarios/{self._scenario(scenario, team)}/interface"
        now = self._call("GET", path).get("interface") or {}
        now["input"] = inputs
        if outputs is not None:
            now["output"] = outputs
        done = self._call("PATCH", path, json={"interface": now})
        return ok(pick(done.get("interface"), "input", "output"))

    # ── folders and labels ───────────────────────────────────────────

    def _folders(self, team: int) -> List[Dict[str, Any]]:
        """All folders, flat, each with its path."""
        found = self._call(
            "GET", "/scenarios-folders", params={"teamId": team, "childrenDepth": "all"}
        )
        rows: List[Dict[str, Any]] = []

        def walk(folders: List[Dict[str, Any]], above: str) -> None:
            for one in folders:
                name = f"{above} / {one.get('name')}" if above else str(one.get("name"))
                rows.append(
                    {
                        "id": one.get("id"),
                        "name": name,
                        "scenarios": one.get("scenariosTotal"),
                    }
                )
                walk(one.get("children") or [], name)

        walk(found.get("scenariosFolders") or [], "")
        return rows

    def _folder(self, folder: Any, team: int) -> int:
        """By id, path, or a name that only one folder has."""
        given = str(folder).strip()
        if given.isdigit():
            return int(given)
        rows = self._folders(team)
        wanted = re.sub(r"\s*/\s*", " / ", given).lower()
        ends = [r for r in rows if r["name"].lower().endswith(f" / {wanted}")]
        whole = [r for r in rows if r["name"].lower() == wanted]
        hits = whole or ends
        if len(hits) == 1:
            return int(hits[0]["id"])
        if hits:
            paths = ", ".join(r["name"] for r in hits)
            raise ValueError(
                f"Several folders match '{given}': {paths}. Give the path."
            )
        seen = ", ".join(r["name"] for r in rows[:30]) or "none"
        raise ValueError(f"There is no folder '{given}'. There are: {seen}.")

    def list_folders(self, team: Optional[str] = None) -> Result:
        return ok({"folders": self._folders(self._team(team))})

    def create_folder(
        self, name: str, inside: Optional[str] = None, team: Optional[str] = None
    ) -> Result:
        where = self._team(team)
        body = {
            "name": name,
            "teamId": where,
            "parentId": self._folder(inside, where) if inside else None,
        }
        made = self._call("POST", "/scenarios-folders", json=clean(body))
        return ok(pick(made.get("scenarioFolder"), "id", "name", "path"))

    def update_folder(
        self,
        folder: str,
        name: Optional[str] = None,
        inside: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """``inside`` "none" moves it to the top."""
        where = self._team(team)
        body: Dict[str, Any] = clean({"name": name})
        if inside:
            top = inside.strip().lower() == "none"
            body["parentId"] = None if top else self._folder(inside, where)
        if not body:
            raise ValueError("Give a new name or a new place.")
        path = f"/scenarios-folders/{self._folder(folder, where)}"
        done = self._call("PATCH", path, json=body)
        return ok(pick(done.get("scenarioFolder"), "id", "name", "path"))

    def delete_folder(self, folder: str, team: Optional[str] = None) -> Result:
        found = self._folder(folder, self._team(team))
        self._call("DELETE", f"/scenarios-folders/{found}")
        return ok({"deleted": found, "note": "Its scenarios are one level higher now."})

    def move_scenarios(
        self, scenarios: List[Any], folder: str, team: Optional[str] = None
    ) -> Result:
        """``folder`` "none" takes them out of every folder."""
        where = self._team(team)
        out = folder.strip().lower() == "none"
        body = {
            "teamId": where,
            "scenarioIds": [self._scenario(s, where) for s in scenarios],
            "targetFolderId": None if out else self._folder(folder, where),
        }
        done = self._call("POST", "/scenarios-folders/move-scenarios", json=body)
        return ok({"moved": done.get("movedScenarioIds")})

    def _label_rows(self, team: int) -> List[Dict[str, Any]]:
        found = self._call("GET", "/scenario-labels", params={"teamId": team})
        return found.get("labels") or []

    def _labels(self, labels: Optional[List[Any]], team: int) -> List[int]:
        if not labels:
            return []
        rows = self._label_rows(team)
        return [int(self._one(rows, label, "label")["id"]) for label in labels]

    def list_labels(self, team: Optional[str] = None) -> Result:
        keep = ("id", "name", "colour", "description", "scenariosCount")
        rows = self._label_rows(self._team(team))
        return ok({"labels": [pick(r, *keep) for r in rows]})

    def create_label(
        self,
        name: str,
        color: str = "neutral",
        description: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = {
            "teamId": self._team(team),
            "name": name,
            "colour": color,
            "description": description,
        }
        made = self._call("POST", "/scenario-labels", json=clean(body))
        return ok(pick(made.get("label"), "id", "name", "colour"))

    def delete_label(self, label: str, team: Optional[str] = None) -> Result:
        found = self._labels([label], self._team(team))[0]
        self._call("DELETE", f"/scenario-labels/{found}")
        return ok({"deleted": found})

    def set_scenario_labels(
        self,
        scenarios: List[Any],
        add: Optional[List[Any]] = None,
        remove: Optional[List[Any]] = None,
        team: Optional[str] = None,
    ) -> Result:
        if not add and not remove:
            raise ValueError("Give labels to add or to remove.")
        where = self._team(team)
        ids = [self._scenario(s, where) for s in scenarios]
        for step, labels in (("assign", add), ("unassign", remove)):
            if labels:
                body = {
                    "teamId": where,
                    "labelIds": self._labels(labels, where),
                    "scenarioIds": ids,
                }
                self._call("POST", f"/scenario-labels/{step}-scenarios", json=body)
        return ok({"scenarios": ids, "added": add or [], "removed": remove or []})

    # ── runs ─────────────────────────────────────────────────────────

    @staticmethod
    def _status(status: Optional[str]) -> Optional[int]:
        if not status:
            return None
        for number, name in STATUS.items():
            if name == status.strip().lower():
                return number
        raise ValueError("status is success, warning or error.")

    def list_runs(
        self,
        scenario: str,
        status: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 20,
        page: int = 0,
        team: Optional[str] = None,
    ) -> Result:
        params = {
            "status": self._status(status),
            "from": moment(since),
            "to": moment(until, end=True),
            "pg[sortDir]": "desc",
        }
        path = f"/scenarios/{self._scenario(scenario, team)}/logs"
        found = self._call("GET", path, params=self._window(limit, page, **params))
        logs = found.get("scenarioLogs") or []
        # The log also holds edits and on/off switches.
        runs = [lean_run(r) for r in logs if r.get("status") or r.get("displayStatus")]
        return ok(clean({"runs": runs, "next_page": self._next(logs, limit, page)}))

    def find_runs(
        self,
        error_words: Optional[str] = None,
        status: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        whole_organization: bool = False,
        limit: int = 50,
        page: int = 0,
        team: Optional[str] = None,
    ) -> Result:
        """Over all scenarios. Make looks at whole days, seven by default."""
        where = self._team_row(team)
        wanted = self._status(status)
        body = {
            "errorMessage": (error_words or "")[:100],
            "status": [wanted] if wanted else None,
            "from": moment(since),
            "to": moment(until, end=True),
            "teamId": None if whole_organization else where["id"],
            "pageSize": within(limit, 500),
            "pageIndex": int(page or 0),
        }
        path = f"/organizations/{where['organization_id']}/scenarios/executions/search"
        rows = (
            self._call("POST", path, json=clean(body), safe=True).get("results") or []
        )
        more = int(page or 0) + 1 if len(rows) >= within(limit, 500) else None
        return ok(clean({"runs": [lean_run(r) for r in rows], "next_page": more}))

    def get_run(
        self,
        scenario: str,
        run_id: str,
        wait_seconds: int = 0,
        team: Optional[str] = None,
    ) -> Result:
        path = f"/scenarios/{self._scenario(scenario, team)}"
        log = self._log(path, run_id)
        if log.get("status") not in STATUS.values():
            waited = self._result(path, run_id, max(int(wait_seconds or 0), 1))
            return ok({**self._log(path, run_id), **waited["result"]})
        try:
            more = self._call("GET", f"{path}/executions/{seg(run_id)}")
        except ApiError as e:
            if e.status != 404:
                raise
            more = {}  # Make keeps the outputs for a shorter time than the log
        return ok(compact({**log, **pick(more, "outputs", "error")}))

    def _log(self, path: str, run_id: str) -> Dict[str, Any]:
        """The entry of a run; empty until Make has written it."""
        try:
            found = self._call("GET", f"{path}/logs/{seg(run_id)}")
        except ApiError as e:
            if e.status != 404:
                raise
            return {}
        return lean_run(found.get("scenarioLog") or {})

    def replay_runs(
        self, scenario: str, run_ids: List[str], team: Optional[str] = None
    ) -> Result:
        """Again, with the same data and today's version of the scenario."""
        path = f"/scenarios/{self._scenario(scenario, team)}/replay"
        done = self._call("POST", path, json={"executionIds": run_ids})
        keep = ("executionId", "replayExecutionId", "message")
        return ok(
            {
                "started": [pick(r, *keep) for r in done.get("replayed") or []],
                "failed": [pick(r, *keep) for r in done.get("failed") or []],
            }
        )

    def stop_run(
        self,
        scenario: str,
        run_id: str,
        at_once: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        found = self._scenario(scenario, team)
        path = f"/scenarios/{found}/executions/{seg(run_id)}/stop"
        self._call("POST", path, json={"force": at_once})
        return ok({"stopped": run_id})

    def list_incomplete_runs(
        self, scenario: str, status: Optional[str] = None, team: Optional[str] = None
    ) -> Result:
        params = {"scenarioId": self._scenario(scenario, team), "status": status}
        rows = self._call("GET", "/dlqs", params=params).get("dlqs") or []
        keep = ("id", "reason", "created", "resolved", "attempts", "executionId")
        return ok({"incomplete_runs": [pick(r, *keep) for r in rows]})

    def get_incomplete_run(self, incomplete_id: str) -> Result:
        """With the data it stopped at."""
        path = f"/dlqs/{seg(incomplete_id)}"
        row = self._call("GET", path).get("dlq") or {}
        bundle = self._call("GET", f"{path}/bundle")
        keep = ("id", "scenarioId", "scenarioName", "created", "resolved", "attempts")
        return ok(
            {**pick(row, *keep, "executionId"), "data": bundle.get("response", bundle)}
        )

    def _incomplete(
        self, ids: Optional[List[str]], all_of_them: bool
    ) -> Dict[str, Any]:
        if bool(ids) == bool(all_of_them):
            raise ValueError("Give ids, or set all_of_them to true.")
        return {"all": True} if all_of_them else {"ids": ids}

    def retry_incomplete_runs(
        self,
        scenario: str,
        ids: Optional[List[str]] = None,
        all_of_them: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        body = self._incomplete(ids, all_of_them)
        params = {"scenarioId": self._scenario(scenario, team)}
        done = self._call("POST", "/dlqs/retry", params=params, json=body)
        return ok({"retrying": done.get("dlqs") or []})

    def delete_incomplete_runs(
        self,
        scenario: str,
        ids: Optional[List[str]] = None,
        all_of_them: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        body = self._incomplete(ids, all_of_them)
        params = {"scenarioId": self._scenario(scenario, team), "confirmed": True}
        done = self._call("DELETE", "/dlqs", params=params, json=body)
        return ok({"deleted": done.get("dlqs") or []})

    # ── data stores ──────────────────────────────────────────────────

    def _stores(self, team: Any) -> List[Dict[str, Any]]:
        params = self._window(100, 0, teamId=self._team(team))
        return self._call("GET", "/data-stores", params=params).get("dataStores") or []

    def _store(self, store: Any, team: Any = None) -> int:
        given = str(store).strip()
        if given.isdigit():
            return int(given)
        return int(self._one(self._stores(team), given, "data store")["id"])

    def list_data_stores(self, team: Optional[str] = None) -> Result:
        keep = ("id", "name", "records", "size", "maxSize", "datastructureId")
        return ok({"data_stores": [pick(s, *keep) for s in self._stores(team)]})

    def create_data_store(
        self,
        name: str,
        fields: List[Dict[str, Any]],
        size_mb: int = 1,
        team: Optional[str] = None,
    ) -> Result:
        """With a data structure of its own that holds the fields."""
        where = self._team(team)
        shape = self._structure(name, fields, False, where)
        body = {
            "name": name,
            "teamId": where,
            "datastructureId": shape["id"],
            "maxSizeMB": max(int(size_mb), 1),
        }
        try:
            made = self._call("POST", "/data-stores", json=body).get("dataStore") or {}
        except ValueError:
            # Leave nothing behind of a store that was not made.
            self._call("DELETE", f"/data-structures/{shape['id']}")
            raise
        return ok(pick(made, "id", "name", "datastructureId", "maxSize"))

    def update_data_store(
        self,
        store: str,
        name: Optional[str] = None,
        size_mb: Optional[int] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = clean({"name": name, "maxSizeMB": size_mb})
        if not body:
            raise ValueError("Give a new name or a new size.")
        path = f"/data-stores/{self._store(store, team)}"
        done = self._call("PATCH", path, json=body).get("dataStore")
        return ok(pick(done, "id", "name", "maxSize"))

    def delete_data_store(
        self, store: str, even_if_used: bool = False, team: Optional[str] = None
    ) -> Result:
        found = self._store(store, team)
        params = {"teamId": self._team(team), "confirmed": even_if_used or None}
        self._call("DELETE", "/data-stores", params=params, json={"ids": [found]})
        return ok({"deleted": found})

    def list_records(
        self, store: str, limit: int = 50, page: int = 0, team: Optional[str] = None
    ) -> Result:
        path = f"/data-stores/{self._store(store, team)}/data"
        found = self._call("GET", path, params=self._window(limit, page))
        rows = found.get("records") or []
        out = {
            "records": [{"key": r.get("key"), "data": r.get("data")} for r in rows],
            "total": found.get("count"),
            "next_page": self._next(rows, limit, page),
        }
        return ok(clean(out))

    def add_record(
        self,
        store: str,
        data: Dict[str, Any],
        key: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        path = f"/data-stores/{self._store(store, team)}/data"
        body = clean({"key": key, "data": data})
        return ok(pick(self._call("POST", path, json=body), "key", "data"))

    def update_record(
        self,
        store: str,
        key: str,
        data: Dict[str, Any],
        replace: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        """``replace`` empties the fields that are not given."""
        path = f"/data-stores/{self._store(store, team)}/data/{seg(key)}"
        done = self._call("PUT" if replace else "PATCH", path, json=data)
        return ok(pick(done, "key", "data"))

    def delete_records(
        self,
        store: str,
        keys: Optional[List[str]] = None,
        all_of_them: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        if bool(keys) == bool(all_of_them):
            raise ValueError("Give keys, or set all_of_them to true.")
        path = f"/data-stores/{self._store(store, team)}/data"
        body = {"all": True} if all_of_them else {"keys": keys}
        done = self._call("DELETE", path, params={"confirmed": True}, json=body)
        return ok({"deleted": done.get("keys") or keys or "all"})

    def _structures(self, team: Any) -> List[Dict[str, Any]]:
        params = self._window(100, 0, teamId=self._team(team))
        found = self._call("GET", "/data-structures", params=params)
        return found.get("dataStructures") or []

    def _structure(
        self, name: str, fields: List[Dict[str, Any]], strict: bool, team: int
    ) -> Dict[str, Any]:
        body = {"teamId": team, "name": name, "strict": strict, "spec": fields}
        return self._call("POST", "/data-structures", json=body)["dataStructure"]

    def _structure_id(self, structure: Any, team: Any) -> int:
        given = str(structure).strip()
        if given.isdigit():
            return int(given)
        return int(self._one(self._structures(team), given, "data structure")["id"])

    def list_data_structures(self, team: Optional[str] = None) -> Result:
        rows = [pick(s, "id", "name", "strict", "spec") for s in self._structures(team)]
        return ok({"data_structures": rows})

    def create_data_structure(
        self,
        name: str,
        fields: List[Dict[str, Any]],
        strict: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        made = self._structure(name, fields, strict, self._team(team))
        return ok(pick(made, "id", "name", "strict", "spec"))

    def update_data_structure(
        self,
        structure: str,
        name: Optional[str] = None,
        fields: Optional[List[Dict[str, Any]]] = None,
        strict: Optional[bool] = None,
        team: Optional[str] = None,
    ) -> Result:
        """``fields`` replaces the whole list."""
        body = clean({"name": name, "spec": fields, "strict": strict})
        if not body:
            raise ValueError("Give at least one thing to change.")
        path = f"/data-structures/{self._structure_id(structure, team)}"
        done = self._call("PATCH", path, json=body).get("dataStructure")
        return ok(pick(done, "id", "name", "strict", "spec"))

    def delete_data_structure(
        self, structure: str, even_if_used: bool = False, team: Optional[str] = None
    ) -> Result:
        found = self._structure_id(structure, team)
        params = {"confirmed": even_if_used or None}
        self._call("DELETE", f"/data-structures/{found}", params=params)
        return ok({"deleted": found})

    # ── webhooks ─────────────────────────────────────────────────────

    @staticmethod
    def _lean_hook(hook: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                **pick(hook, "id", "name", "url", "enabled"),
                "kind": hook.get("typeName"),
                "scenario_id": hook.get("scenarioId"),
                "waiting": hook.get("queueCount"),
                "unused_for_long": hook.get("gone") or None,
            }
        )

    def _hooks(self, team: Any, **params: Any) -> List[Dict[str, Any]]:
        query = {"teamId": self._team(team), **params}
        return self._call("GET", "/hooks", params=query).get("hooks") or []

    def _hook(self, webhook: Any, team: Any = None) -> int:
        given = str(webhook).strip()
        if given.isdigit():
            return int(given)
        rows = self._hooks(team)
        by_url = [r for r in rows if r.get("url") and r["url"] == given]
        return int((by_url or [self._one(rows, given, "webhook")])[0]["id"])

    def list_webhooks(
        self, unused_only: bool = False, team: Optional[str] = None
    ) -> Result:
        rows = self._hooks(team, assigned=False if unused_only else None)
        return ok({"webhooks": [self._lean_hook(h) for h in rows]})

    def get_webhook(self, webhook: str, team: Optional[str] = None) -> Result:
        """With the fields it learned and the items that wait."""
        found = self._hook(webhook, team)
        hook = self._call("GET", f"/hooks/{found}").get("hook") or {}
        state = self._call("GET", f"/hooks/{found}/ping")
        out = {**self._lean_hook(hook), "fields": state.get("dataStructure")}
        out["learning"] = state.get("learning") or None
        if hook.get("queueCount"):
            params = {"pg[limit]": 10}
            queue = self._call("GET", f"/hooks/{found}/incomings", params=params)
            keep = ("id", "created", "size", "data")
            out["queue"] = [pick(i, *keep) for i in queue.get("incomings") or []]
        return ok(compact(out))

    def create_webhook(
        self,
        name: str,
        kind: str = "webhook",
        with_headers: bool = False,
        with_method: bool = False,
        json_as_text: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        kinds = {"webhook": "gateway-webhook", "mailhook": "gateway-mailhook"}
        if kind not in kinds:
            raise ValueError("kind is webhook or mailhook.")
        body = {
            "name": name,
            "teamId": str(self._team(team)),
            "typeName": kinds[kind],
            "method": with_method,
            "headers": with_headers,
            "stringify": json_as_text,
        }
        made = self._call("POST", "/hooks", json=body)
        return ok(self._lean_hook(made.get("hook") or {}))

    def update_webhook(
        self,
        webhook: str,
        name: Optional[str] = None,
        enabled: Optional[bool] = None,
        team: Optional[str] = None,
    ) -> Result:
        if not name and enabled is None:
            raise ValueError("Give a new name, or enabled.")
        found = self._hook(webhook, team)
        if name:
            self._call("PATCH", f"/hooks/{found}", json={"name": name})
        if enabled is not None:
            step = "enable" if enabled else "disable"
            self._call("POST", f"/hooks/{found}/{step}")
        return ok(clean({"id": found, "name": name, "enabled": enabled}))

    def delete_webhook(
        self, webhook: str, even_if_used: bool = False, team: Optional[str] = None
    ) -> Result:
        found = self._hook(webhook, team)
        params = {"confirmed": even_if_used or None}
        self._call("DELETE", f"/hooks/{found}", params=params)
        return ok({"deleted": found})

    def list_webhook_calls(
        self,
        webhook: str,
        call_id: Optional[str] = None,
        limit: int = 20,
        page: int = 0,
        team: Optional[str] = None,
    ) -> Result:
        """Past calls, or one of them with what was sent."""
        path = f"/hooks/{self._hook(webhook, team)}/logs"
        if call_id:
            one = self._call("GET", f"{path}/{seg(call_id)}").get("hookLog") or {}
            return ok({**self._lean_call(one), "data": compact(one.get("data"))})
        found = self._call("GET", path, params=self._window(limit, page))
        rows = found.get("hookLogs") or []
        out = {
            "calls": [self._lean_call(r) for r in rows],
            "next_page": self._next(rows, limit, page),
        }
        return ok(clean(out))

    @staticmethod
    def _lean_call(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": row.get("id"),
            "at": row.get("loggedAt"),
            "status": STATUS.get(row.get("statusId"), "unknown"),
        }

    def delete_webhook_queue(
        self,
        webhook: str,
        ids: Optional[List[str]] = None,
        all_of_them: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        """Waiting items; their scenario never sees them."""
        body = self._incomplete(ids, all_of_them)
        path = f"/hooks/{self._hook(webhook, team)}/incomings"
        done = self._call("DELETE", path, params={"confirmed": True}, json=body)
        return ok({"deleted": done.get("incomings") or []})

    # ── connections ──────────────────────────────────────────────────

    def list_connections(self, team: Optional[str] = None) -> Result:
        params = {"teamId": self._team(team)}
        rows = self._call("GET", "/connections", params=params).get("connections") or []
        found = [
            compact(
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "app": c.get("accountLabel") or c.get("accountName"),
                    "type": c.get("accountName"),
                    "account": (c.get("metadata") or {}).get("value"),
                    "expires": c.get("expire"),
                    "used_by": [s.get("name") for s in c.get("scenarioUsages") or []],
                }
            )
            for c in rows
        ]
        return ok({"connections": found})

    def test_connection(self, connection_id: str) -> Result:
        done = self._call("POST", f"/connections/{seg(connection_id)}/test", safe=True)
        return ok({"id": connection_id, "works": bool(done.get("verified"))})

    def rename_connection(self, connection_id: str, name: str) -> Result:
        path = f"/connections/{seg(connection_id)}"
        done = self._call("PATCH", path, json={"name": name}).get("connection")
        return ok(pick(done, "id", "name"))

    def delete_connection(
        self, connection_id: str, even_if_used: bool = False
    ) -> Result:
        params = {"confirmed": even_if_used or None}
        self._call("DELETE", f"/connections/{seg(connection_id)}", params=params)
        return ok({"deleted": connection_id})

    def request_connection(
        self,
        app: str,
        name: Optional[str] = None,
        modules: Optional[List[str]] = None,
        team: Optional[str] = None,
    ) -> Result:
        """A page at Make where the user signs in to an app. Nothing secret
        passes through here."""
        cred = self._load()
        body = {
            "name": name or f"Connect {app}",
            "teamId": self._team(team),
            "credentials": [
                clean(
                    {
                        "appName": app,
                        "appModules": modules or ["*"],
                        "nameOverride": name,
                    }
                )
            ],
            "provider": {"providerMakeUserId": int(cred.user_id)},
        }
        made = self._call("POST", "/credential-requests/requests/v2", json=body)
        request = made.get("request") or {}
        return ok(
            {
                "link": made.get("publicUri"),
                "request_id": request.get("id"),
                "note": "The user opens the link and signs in to the app.",
            }
        )

    def list_connection_requests(self, team: Optional[str] = None) -> Result:
        params = {"teamId": self._team(team)}
        found = self._call("GET", "/credential-requests/requests", params=params)
        keep = ("id", "name", "status", "createdAt", "expiresAt")
        return ok({"requests": [pick(r, *keep) for r in found.get("requests") or []]})

    # ── templates ────────────────────────────────────────────────────

    def find_templates(
        self,
        words: Optional[str] = None,
        apps: Optional[List[str]] = None,
        limit: int = 20,
        page: int = 0,
    ) -> Result:
        params = self._window(
            limit, page, name=words, includeEn=True, **{"usedApps[]": apps or None}
        )
        rows = self._call("GET", "/templates/public", params=params)
        rows = rows.get("templatesPublic") or []
        keep = ("id", "name", "description", "url", "usedApps", "usage")
        out = {
            "templates": [pick(t, *keep) for t in rows],
            "next_page": self._next(rows, limit, page),
        }
        return ok(clean(out))

    def get_template(self, template: str) -> Result:
        """``template`` is the url part from find_templates."""
        path = f"/templates/public/{seg(template)}"
        about = self._call("GET", path).get("templatePublic")
        got = self._call("GET", f"{path}/blueprint")
        return ok(
            compact(
                {
                    **pick(about, "id", "name", "description", "usedApps"),
                    "schedule": got.get("scheduling"),
                    "blueprint": got.get("blueprint"),
                }
            )
        )

    def create_scenario_from_template(
        self,
        template: str,
        name: Optional[str] = None,
        schedule: Optional[Dict[str, Any]] = None,
        folder: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        """The connections and settings of its modules are empty at first."""
        path = f"/templates/public/{seg(template)}"
        about = self._call("GET", path).get("templatePublic") or {}
        got = self._call("GET", f"{path}/blueprint")
        design = blueprint_of(got.get("blueprint"))
        design = {**design, "name": name or design.get("name") or about.get("name")}
        when = schedule or got.get("scheduling")
        return self._create(design, when, folder, None, team, about.get("id"))

    # ── variables ────────────────────────────────────────────────────

    def _variables(self, team: Any, whole_organization: bool) -> str:
        if whole_organization:
            return f"/organizations/{self._team_row(team)['organization_id']}/variables"
        return f"/teams/{self._team(team)}/variables"

    def _variable_rows(self, path: str) -> List[Dict[str, Any]]:
        body = self._call("GET", path)
        rows = body.get("teamVariables") or body.get("organizationVariables") or []
        return rows if isinstance(rows, list) else [rows]

    def list_variables(
        self, whole_organization: bool = False, team: Optional[str] = None
    ) -> Result:
        types = {number: name for name, number in VARIABLE_TYPES.items()}
        rows = self._variable_rows(self._variables(team, whole_organization))
        found = [
            {
                "name": v.get("name"),
                "value": v.get("value"),
                "type": types.get(v.get("typeId")),
                "from_make": bool(v.get("isSystem")),
            }
            for v in rows
        ]
        return ok({"variables": found})

    def set_variable(
        self,
        name: str,
        value: str,
        kind: str = "string",
        whole_organization: bool = False,
        team: Optional[str] = None,
    ) -> Result:
        """Changes the variable, or makes it."""
        if kind not in VARIABLE_TYPES:
            raise ValueError(f"kind is {', '.join(VARIABLE_TYPES)}.")
        typed: Any = str(value)
        if kind in ("number", "boolean"):
            try:
                typed = json.loads(typed.strip().lower())
            except ValueError:
                typed = None
            wanted = bool if kind == "boolean" else (int, float)
            if not isinstance(typed, wanted) or (
                kind == "number" and isinstance(typed, bool)
            ):
                raise ValueError(f"'{value}' is no {kind}.")
        body = {"typeId": VARIABLE_TYPES[kind], "value": typed}
        path = self._variables(team, whole_organization)
        if any(v.get("name") == name for v in self._variable_rows(path)):
            self._call("PATCH", f"{path}/{seg(name)}", json=body)
        else:
            self._call("POST", path, json={**body, "name": name})
        return ok({"name": name, "value": typed, "type": kind})

    def delete_variable(
        self, name: str, whole_organization: bool = False, team: Optional[str] = None
    ) -> Result:
        path = f"{self._variables(team, whole_organization)}/{seg(name)}"
        self._call("DELETE", path, params={"confirmed": True})
        return ok({"deleted": name})

    # ── AI agents ────────────────────────────────────────────────────

    def list_ai_agents(self, team: Optional[str] = None) -> Result:
        body = self._call(
            "GET", "/ai-agents/v1/agents", params={"teamId": self._team(team)}
        )
        rows = body if isinstance(body, list) else body.get("agents", [body])
        keep = ("id", "name", "defaultModel")
        return ok({"agents": [pick(a, *keep) for a in rows if a.get("id")]})

    def get_ai_agent(self, agent_id: str, team: Optional[str] = None) -> Result:
        path = f"/ai-agents/v1/agents/{seg(agent_id)}"
        found = self._call("GET", path, params={"teamId": self._team(team)})
        keep = ("id", "name", "systemPrompt", "defaultModel", "scenarios", "mcpConfigs")
        return ok(pick(found.get("agent", found), *keep, "contexts"))

    def ask_ai_agent(
        self,
        agent_id: str,
        message: str,
        thread_id: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = {
            "messages": [{"role": "user", "content": message}],
            "threadId": thread_id,
            "config": {},
        }
        done = self._call(
            "POST",
            f"/ai-agents/v1/agents/{seg(agent_id)}/run",
            params={"teamId": self._team(team)},
            json=clean(body),
            timeout=330.0,
        )
        tools = [
            call.get("name")
            for step in done.get("executionSteps") or []
            for call in step.get("toolCalls") or []
        ]
        out = {
            "answer": done.get("response"),
            "data": done.get("jsonResponse"),
            "thread_id": done.get("threadId"),
            "tools_used": tools,
        }
        return ok(compact(out))
