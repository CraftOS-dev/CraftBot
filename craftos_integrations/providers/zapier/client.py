"""Zapier client: actions in 10,000+ apps, connections, skills and Zaps.

Everything goes through Zapier's hosted server, which runs each action with
the app connections the user has at Zapier. A server is in one of two modes:
in "agentic" mode it has fixed tools that find, enable and run actions; in
"managed" mode every action the user picked is a tool of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._mcp import McpTools
from .._rest import (
    ApiError,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    text,
    within,
)

HOST = "https://mcp.zapier.com"
HOSTED = f"{HOST}/api/v1/connect"
RUN_TIMEOUT = 180.0
BUILD_SKILL = "zapier:build-workflows"
_ALL_ACTIONS = "Everything the action returns."


@dataclass
class ZapierCredential(RestCredential):
    pass


ZAPIER = IntegrationSpec(
    name="zapier",
    platform_id="zapier",
    cred_class=ZapierCredential,
    cred_file="zapier.json",
)
SIGN_IN = SignIn(
    authorize_url=f"{HOST}/oauth/authorize",
    token_url=f"{HOST}/api/v1/oauth/token",
    scopes=("openid", "profile", "email"),
    register_url=f"{HOST}/api/v1/oauth/register",
    registration_file="zapier_app.json",
    resource=HOSTED,
)

# What an input may be called. Zapier does not publish the inputs of the tools
# that build Zaps, so they are matched with the tool's own list.
NAMES: Dict[str, Tuple[str, ...]] = {
    "zap": ("workflow_id", "workflow", "id"),
    "draft": ("draft_id", "workflow_draft_id", "draft", "id"),
    "version": ("version_id", "workflow_version_id", "version", "id"),
    "run": ("run_id", "workflow_run_id", "run", "id"),
    "durable_run": ("durable_run_id", "run_id", "durable_run", "run", "id"),
    "trigger": ("trigger_id", "trigger_run_id", "trigger", "id"),
    "classic_zap": ("zap_id", "classic_zap_id", "id"),
    "name": ("name", "title"),
    "description": ("description",),
    "inputs": ("input", "inputs", "payload", "data", "params"),
    "app": ("app", "selected_api", "app_key"),
    "action": ("action", "trigger", "trigger_key", "action_key", "key"),
    "field": ("field", "field_key", "field_id", "input_field"),
    "params": ("params", "inputs", "values"),
    "connection": ("connection_id", "connection"),
    "search": ("search", "query"),
    "kind": ("kind",),
    "page": ("cursor", "page_token"),
    "limit": ("limit", "page_size"),
    "full": ("include_results",),
}


def plain(name: str) -> str:
    """``workflowId`` and ``workflow_id`` are the same name."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def fit(schema: Dict[str, Any], given: Dict[str, Any]) -> Dict[str, Any]:
    """``given`` under the names that the tool uses."""
    fields = {plain(f): f for f in schema.get("properties") or {}}
    out: Dict[str, Any] = {}
    for key, value in given.items():
        if value is None or value == "":
            continue
        names = NAMES.get(key, (key,))
        place = next(
            (
                fields[plain(n)]
                for n in names
                if plain(n) in fields and fields[plain(n)] not in out
            ),
            None,
        )
        if place is None and fields and key in ("page", "limit", "search", "kind"):
            continue  # the tool has no such filter
        out[place or names[0]] = value
    return out


@register_client
class ZapierClient(RestClient):
    spec = ZAPIER
    PLATFORM_ID = ZAPIER.platform_id
    SERVICE = "Zapier"
    CREDENTIAL = ZapierCredential
    SIGN_IN = SIGN_IN

    def __init__(self) -> None:
        super().__init__()
        self._hosted = McpTools(self, HOSTED)

    # ── the hosted server ────────────────────────────────────────────

    def _tool(
        self, _name: str, _safe: bool = False, _timeout: float = 60.0, **given: Any
    ) -> Any:
        if _name not in self._hosted.known():
            raise ValueError(self._lacks(_name))
        return self._hosted.call(_name, clean(given), timeout=_timeout, safe=_safe)

    def _lacks(self, name: str) -> str:
        """Why a tool is not there."""
        if "inspect_zapier_actions" not in self._hosted.known():
            return (
                "This Zapier server is in managed mode: only the actions picked at "
                "mcp.zapier.com work. See them with list_zapier_tools and run them "
                "with call_zapier_tool, or switch the server to agentic mode there."
            )
        return (
            f"Zapier does not offer this for the account yet ({name}). Building Zaps "
            "may have to be turned on: on Enterprise plans an owner does it under "
            "Beta features, Next Gen Zaps."
        )

    def _fitted(self, _name: str, _safe: bool = False, **given: Any) -> Any:
        """A tool whose input names are read from the server."""
        schema = (self._hosted.known().get(_name) or {}).get("inputSchema") or {}
        return self._tool(_name, _safe, RUN_TIMEOUT, **fit(schema, given))

    def check(self) -> None:
        """Raises when the way in does not work."""
        self._hosted.known(fresh=True)

    def userinfo(self) -> Dict[str, Any]:
        found = self._call("GET", f"{HOST}/api/v1/oauth/userinfo")
        return found if isinstance(found, dict) else {}

    def get_account(self) -> Result:
        cred = self._load()
        tools = self._hosted.known(fresh=True)
        agentic = "inspect_zapier_actions" in tools
        return ok(
            compact(
                {
                    "name": cred.name,
                    "email": cred.email,
                    "connected_with": "sign-in"
                    if cred.kind == "oauth"
                    else "connection token",
                    "mode": "agentic" if agentic else "managed",
                    "can_build_zaps": "create_workflow" in tools,
                    "tools": len(tools),
                }
            )
        )

    def list_tools(self, search: Optional[str] = None) -> Result:
        wanted = str(search or "").lower().split()
        found = []
        for name, tool in sorted(self._hosted.known(fresh=True).items()):
            about = str(tool.get("description") or "")
            if not all(w in f"{name} {about}".lower() for w in wanted):
                continue
            schema = tool.get("inputSchema") or {}
            needed = schema.get("required") or []
            found.append(
                compact(
                    {
                        "name": name,
                        "description": about[:400],
                        "inputs": {
                            k: compact(
                                {
                                    "type": v.get("type"),
                                    "about": str(v.get("description") or "")[:200],
                                    "required": k in needed or None,
                                    "choices": v.get("enum"),
                                }
                            )
                            for k, v in (schema.get("properties") or {}).items()
                        },
                    }
                )
            )
        return ok({"tools": found})

    def call_tool(self, name: str, inputs: Optional[Dict[str, Any]] = None) -> Result:
        if name not in self._hosted.known():
            raise ValueError(f"There is no tool '{name}'. See list_zapier_tools.")
        return ok(self._hosted.call(name, inputs or {}, timeout=RUN_TIMEOUT))

    # ── actions in apps ──────────────────────────────────────────────

    def list_actions(
        self, app: Optional[str] = None, action: Optional[str] = None
    ) -> Result:
        """The enabled actions, of all apps or one."""
        found = self._tool("inspect_zapier_actions", True, action=action)
        if not app:
            return ok(found)
        low = plain(app)

        def about(row: Any) -> bool:
            words = [text(v) for v in row.values()] if isinstance(row, dict) else []
            return any(low in plain(w) for w in words)

        for key, rows in found.items() if isinstance(found, dict) else ():
            if isinstance(rows, list) and rows:
                found = {**found, key: [r for r in rows if about(r)]}
        return ok(found)

    def get_action(
        self, tool_name: str, params: Optional[Dict[str, Any]] = None
    ) -> Result:
        """The inputs of one action. ``params`` holds what is known already,
        because some inputs depend on others."""
        return ok(
            self._tool(
                "inspect_zapier_actions", True, tool_name=tool_name, params=params
            )
        )

    def get_choices(
        self,
        tool_name: str,
        field: str,
        search: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        connection_id: Optional[str] = None,
        page: Optional[str] = None,
    ) -> Result:
        """The values an input may have: channels, sheets, boards..."""
        return ok(
            self._tool(
                "inspect_zapier_actions",
                True,
                tool_name=tool_name,
                enum_property=field,
                enum_search=search,
                enum_cursor=page,
                params=params,
                connection_id=connection_id,
            )
        )

    def find_actions(
        self, app: Optional[str] = None, action: Optional[str] = None
    ) -> Result:
        schema = (self._hosted.known().get("discover_zapier_actions") or {}).get(
            "inputSchema"
        ) or {}
        given = {"app": app}
        if action and "action" in (schema.get("properties") or {}):
            given["action"] = action
        return ok(self._tool("discover_zapier_actions", True, **given))

    def enable_action(self, app: str, action: Optional[str] = None) -> Result:
        return ok(self._tool("enable_zapier_action", app=app, action=action))

    def disable_action(self, app: str, action: Optional[str] = None) -> Result:
        return ok(self._tool("disable_zapier_action", app=app, action=action))

    def set_up(self) -> Result:
        """Enable the actions of every app the user has connected."""
        return ok(self._tool("auto_provision_mcp", _timeout=RUN_TIMEOUT))

    def _execute(self, tool: str, safe: bool, **given: Any) -> Result:
        try:
            return ok(self._tool(tool, safe, RUN_TIMEOUT, **given))
        except ApiError as e:
            said = str(e)
            if re.search(r"not (been )?enabled|enable_zapier_action", said, re.I):
                raise ApiError(
                    f"{said} Enable it with enable_zapier_action, then run it again.",
                    e.status,
                    e.body,
                ) from e
            raise

    def run_search(
        self,
        app: str,
        action: str,
        instructions: str,
        params: Optional[Dict[str, Any]] = None,
        output: str = _ALL_ACTIONS,
        connection_id: Optional[str] = None,
    ) -> Result:
        return self._execute(
            "execute_zapier_read_action",
            True,
            app=app,
            action=action,
            instructions=instructions,
            params=params,
            output=output,
            connection_id=connection_id,
        )

    def run_action(
        self,
        app: str,
        action: str,
        instructions: str,
        params: Optional[Dict[str, Any]] = None,
        output: str = _ALL_ACTIONS,
        connection_id: Optional[str] = None,
    ) -> Result:
        return self._execute(
            "execute_zapier_write_action",
            False,
            app=app,
            action=action,
            instructions=instructions,
            params=params,
            output=output,
            connection_id=connection_id,
        )

    # ── connections ──────────────────────────────────────────────────

    def list_connections(
        self,
        selected_api: str,
        include_shared: bool = False,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        return ok(
            self._tool(
                "list_zapier_connections",
                True,
                selected_api=selected_api,
                include_shared=include_shared or None,
                limit=within(limit),
                cursor=page,
            )
        )

    def connect_app(self, selected_api: str) -> Result:
        """A page where the user signs in to one more app."""
        return ok(self._connections(selected_api))

    def set_default_connection(self, selected_api: str, connection_id: str) -> Result:
        return ok(self._connections(selected_api, connection_id))

    def _connections(self, selected_api: str, connection_id: str = "") -> Any:
        """One tool does both: with a connection it becomes the default. Its
        choice of words for that is read from the server."""
        name = "manage_zapier_connections"
        schema = (self._hosted.known().get(name) or {}).get("inputSchema") or {}
        fields = schema.get("properties") or {}
        given: Dict[str, Any] = {"selected_api": selected_api}
        if "selected_api" not in fields and "app" in fields:
            given = {"app": selected_api}
        if connection_id:
            given["connection_id"] = connection_id
        for field in ("action", "operation", "mode"):
            choices = (fields.get(field) or {}).get("enum") or []
            words = (
                ("default",) if connection_id else ("add", "create", "new", "connect")
            )
            pick = next((c for c in choices if any(w in str(c) for w in words)), None)
            if pick:
                given[field] = pick
        return self._tool(name, **given)

    def get_settings_link(self) -> Result:
        return ok(self._tool("get_configuration_url", True))

    # ── skills ───────────────────────────────────────────────────────

    def list_skills(self) -> Result:
        return ok(self._tool("list_zapier_skills", True))

    def get_skill(self, name: str) -> Result:
        return ok(self._tool("get_zapier_skill", True, name=name))

    def create_skill(self, name: str, description: str, content: str) -> Result:
        return ok(
            self._tool(
                "create_zapier_skill",
                name=name,
                description=description,
                skillDefinition=content,
            )
        )

    def update_skill(
        self,
        name: str,
        description: Optional[str] = None,
        content: Optional[str] = None,
        new_name: Optional[str] = None,
    ) -> Result:
        if not any((description, content, new_name)):
            raise ValueError("Give at least one thing to change.")
        tool = "update_zapier_skill"
        schema = (self._hosted.known().get(tool) or {}).get("inputSchema") or {}
        fields = schema.get("properties") or {}
        given = {"name": name, "description": description, "skillDefinition": content}
        if new_name:
            place = next((f for f in ("newName", "new_name") if f in fields), "newName")
            given[place] = new_name
        return ok(self._tool(tool, **given))

    def delete_skill(self, name: str) -> Result:
        return ok(self._tool("delete_zapier_skill", name=name))

    # ── Zaps ─────────────────────────────────────────────────────────

    def list_zaps(self, limit: int = 50, page: Optional[str] = None) -> Result:
        return ok(self._fitted("list_workflows", True, limit=within(limit), page=page))

    def get_zap(self, zap_id: str) -> Result:
        return ok(self._fitted("get_workflow", True, zap=zap_id))

    def create_zap(self, name: str, description: Optional[str] = None) -> Result:
        """An empty Zap. How to fill it is in Zapier's own skill."""
        made = self._fitted("create_workflow", name=name, description=description)
        return ok(
            {
                "zap": made,
                "next": f"Read the skill {BUILD_SKILL} with get_zapier_skill, then "
                "create a draft.",
            }
        )

    def import_classic_zap(self, classic_zap_id: str) -> Result:
        return ok(self._fitted("import_zap_to_workflow", classic_zap=classic_zap_id))

    def update_zap(
        self, zap_id: str, name: Optional[str] = None, description: Optional[str] = None
    ) -> Result:
        if not name and not description:
            raise ValueError("Give at least one thing to change.")
        return ok(
            self._fitted(
                "update_workflow", zap=zap_id, name=name, description=description
            )
        )

    def delete_zap(self, zap_id: str) -> Result:
        return ok(self._fitted("delete_workflow", zap=zap_id))

    def set_zap_on(self, zap_id: str, on: bool = True) -> Result:
        return ok(
            self._fitted("enable_workflow" if on else "disable_workflow", zap=zap_id)
        )

    def run_zap(self, zap_id: str, inputs: Optional[Dict[str, Any]] = None) -> Result:
        return ok(self._fitted("run_workflow", zap=zap_id, inputs=inputs))

    def list_versions(self, zap_id: str) -> Result:
        return ok(self._fitted("list_workflow_versions", True, zap=zap_id))

    def get_version(self, zap_id: str, version_id: str) -> Result:
        return ok(
            self._fitted("get_workflow_version", True, zap=zap_id, version=version_id)
        )

    # ── drafts ───────────────────────────────────────────────────────

    def create_draft(self, zap_id: str) -> Result:
        return ok(self._fitted("create_workflow_draft", zap=zap_id))

    def list_drafts(self, zap_id: str) -> Result:
        return ok(self._fitted("list_workflow_drafts", True, zap=zap_id))

    def get_draft(self, zap_id: str, draft_id: str) -> Result:
        return ok(self._fitted("get_workflow_draft", True, zap=zap_id, draft=draft_id))

    def save_draft(self, zap_id: str, draft_id: str, changes: Dict[str, Any]) -> Result:
        """``changes`` uses the tool's own names: source files, connections,
        trigger and dependencies."""
        if not changes:
            raise ValueError("changes is empty.")
        name = "update_workflow_draft"
        schema = (self._hosted.known().get(name) or {}).get("inputSchema") or {}
        fields = set(schema.get("properties") or {})
        wrong = [c for c in changes if fields and c not in fields]
        if wrong:
            raise ValueError(
                f"Zapier's draft has no '{wrong[0]}'. It takes: "
                f"{', '.join(sorted(fields))}."
            )
        given = fit(schema, {"zap": zap_id, "draft": draft_id})
        return ok(self._tool(name, False, RUN_TIMEOUT, **{**changes, **given}))

    def test_draft(
        self, zap_id: str, draft_id: str, inputs: Optional[Dict[str, Any]] = None
    ) -> Result:
        return ok(
            self._fitted(
                "run_workflow_draft", zap=zap_id, draft=draft_id, inputs=inputs
            )
        )

    def publish_draft(self, zap_id: str, draft_id: str) -> Result:
        return ok(self._fitted("publish_workflow_draft", zap=zap_id, draft=draft_id))

    def discard_draft(self, zap_id: str, draft_id: str) -> Result:
        return ok(self._fitted("discard_workflow_draft", zap=zap_id, draft=draft_id))

    # ── runs ─────────────────────────────────────────────────────────

    def list_runs(
        self,
        zap_id: str,
        kind: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        return ok(
            self._fitted(
                "list_workflow_runs",
                True,
                zap=zap_id,
                kind=kind,
                limit=within(limit),
                page=page,
            )
        )

    def get_run(self, run_id: str, zap_id: Optional[str] = None) -> Result:
        """How a run stands, with its output as soon as there is one."""
        schema = (self._hosted.known().get("check_workflow_run") or {}).get(
            "inputSchema"
        ) or {}
        needs_zap = any(
            plain(f) == "workflowid" for f in schema.get("properties") or {}
        )
        given = {"zap": zap_id} if zap_id and needs_zap else {}
        state = self._fitted("check_workflow_run", True, run=run_id, **given)
        durable = _seek(state, "durablerunid")
        if not durable:
            return ok({"run": state})
        output = self._fitted("get_run_output", True, durable_run=durable)
        return ok({"run": state, "output": output})

    def get_started_run(self, trigger_id: str) -> Result:
        """The run that ``run_zapier_zap`` started."""
        return ok(self._fitted("get_trigger_run", True, trigger=trigger_id))

    # ── triggers ─────────────────────────────────────────────────────

    def find_triggers(self, app: str) -> Result:
        return ok(self._fitted("search_triggers", True, app=app))

    def get_trigger_fields(
        self,
        app: str,
        trigger: str,
        connection_id: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Result:
        given: Dict[str, Any] = {"app": app, "action": trigger}
        if connection_id:
            given["connection"] = connection_id
        if params:
            given["params"] = params
        return ok(self._fitted("get_trigger_fields", True, **given))

    def get_trigger_choices(
        self,
        app: str,
        trigger: str,
        field: str,
        connection_id: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        search: Optional[str] = None,
    ) -> Result:
        given: Dict[str, Any] = {
            "app": app,
            "action": trigger,
            "field": field,
            "search": search,
        }
        if connection_id:
            given["connection"] = connection_id
        if params:
            given["params"] = params
        return ok(self._fitted("get_trigger_field_choices", True, **given))


def _seek(value: Any, name: str) -> str:
    """The first value called ``name`` anywhere in an answer."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if plain(key) == name and text(inner):
                return text(inner)
        value = list(value.values())
    if isinstance(value, list):
        for inner in value:
            found = _seek(inner, name)
            if found:
                return found
    return ""
