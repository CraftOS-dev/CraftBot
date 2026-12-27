"""Settings > Integrations > Composio: the apps in the user's Composio account.

One message (``composio_apps``) with an ``action``; every answer carries the
request id. The page never sees a credential: signing in to an app happens on
Composio's own page, whose link ``connect`` returns.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Tuple

from craftos_integrations.contracts import AccountResolutionError
from craftos_integrations.providers.composio.catalog import LOGO_URL, catalog
from craftos_integrations.providers.composio import triggers
from craftos_integrations.providers.composio.client import (
    KEY_REFUSED,
    SIGNED_OUT,
    brief,
    sign_in_kind,
)


def _catalog(client: Any) -> Dict[str, Any]:
    return {
        # Rows, not objects: 2,500+ of them go over the socket at once.
        "apps": [
            [a.slug, a.name, a.category, sign_in_kind(a), a.tools, a.triggers]
            for a in catalog.apps()
            # Composio's own helper tools, not an app anyone connects.
            if a.slug != "composio"
        ],
        "remembered": client.remembered_apps(),
        "logo_url": LOGO_URL,
    }


def _checked(res: Dict[str, Any]) -> Any:
    if "error" in res:
        raise ValueError(res["error"])
    return res["result"]


def _trigger_state(client: Any) -> Dict[str, Any]:
    """Whether triggers are on, and the ones CraftBot made."""
    access = _checked(client.trigger_access())
    found = client.own_triggers()
    if "error" in found and access["status"] == "on":
        # Composio refusing the approval turns them off; anything else is a
        # problem to show.
        access = _checked(client.trigger_access())
        if access["status"] == "on":
            raise ValueError(found["error"])
    return {"access": access, "triggers": found.get("result") or []}


def _act_on_triggers(client: Any, data: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    action = data.get("action")
    app = str(data.get("app") or "")
    trigger_id = str(data.get("trigger_id") or "")
    instructions = str(data.get("instructions") or "")

    if action == "triggers":
        return _trigger_state(client), ""
    if action == "triggers_on":
        return {"access": _checked(client.turn_on_triggers())}, ""
    if action == "triggers_cancel":
        return {"access": _checked(client.stop_waiting_for_triggers())}, ""
    if action == "triggers_off":
        return {"access": _checked(client.turn_off_triggers()), "triggers": []}, (
            "User turned Composio triggers off from the settings page; the ones "
            "that were on are deleted."
        )
    if action == "trigger_events":
        return {"events": _checked(client.trigger_events(app))}, ""
    if action == "trigger_add":
        made = _checked(
            client.create_trigger(
                app,
                str(data.get("event") or ""),
                data.get("settings") or {},
                app_account=str(data.get("app_account") or ""),
                instructions=instructions,
            )
        )
        if made["status"] != "on":
            raise ValueError(triggers.NOT_ON)
        return _trigger_state(client), (
            f"User added a Composio trigger from the settings page: {made['event']} "
            f"in the app '{app}'."
        )
    if action == "trigger_edit":
        _checked(client.set_trigger_instructions(trigger_id, instructions))
        return _trigger_state(client), ""
    if action == "trigger_restart":
        _checked(client.restart_trigger(trigger_id))
        return _trigger_state(client), ""
    if action == "trigger_delete":
        gone = _checked(client.delete_trigger(trigger_id))
        return _trigger_state(client), (
            f"User deleted a Composio trigger from the settings page: {gone['event']} "
            f"in the app '{gone['app']}'."
        )
    raise ValueError("Unknown action.")


def _act(client: Any, data: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """Run one action → (answer, what to tell the agent)."""
    action = data.get("action")
    app = str(data.get("app") or "")
    account = str(data.get("app_account") or "")

    if str(action).startswith("trigger"):
        return _act_on_triggers(client, data)
    if action == "catalog":
        return _catalog(client), ""
    if action == "status":
        apps = [str(a) for a in data.get("apps") or []]
        found = _checked(client.connections(apps))
        return {"connections": [brief(s) for s in found.values()]}, ""
    if action == "connect":
        opened = _checked(
            client.connect_app(app, another_account=bool(data.get("another")))
        )
        return {"link": opened.get("link", ""), "connection": opened}, ""
    if action == "sign_in_state":
        state = brief(_checked(client.sign_in_state(app)))
        done = state["status"] == "connected"
        return {"connection": state}, (
            f"User connected the app '{app}' in Composio from the settings page."
            if done
            else ""
        )
    if action == "rename":
        nickname = str(data.get("nickname") or "")
        return {
            "connection": _checked(client.rename_app_account(app, nickname, account))
        }, ""
    if action == "disconnect":
        return {"connection": _checked(client.disconnect_app(app, account))}, (
            f"User disconnected an account of the app '{app}' in Composio from the "
            "settings page."
        )
    raise ValueError("Unknown action.")


async def control_apps(
    system: Optional[Any], data: Dict[str, Any]
) -> Tuple[Dict[str, Any], str]:
    """Answer one settings request → (answer, what to tell the agent)."""
    answer = {
        "request_id": data.get("request_id"),
        "action": data.get("action"),
        "account": data.get("account"),
        "app": data.get("app"),
    }
    try:
        if system is None:
            raise ValueError("Connect Composio first.")
        identity = await asyncio.to_thread(
            system.resolve, "composio", data.get("account") or None
        )
        client = await asyncio.to_thread(system.client_for, "composio", identity)
        result, note = await asyncio.to_thread(_act, client, data)
        return {**answer, "success": True, **result}, note
    except (ValueError, LookupError, TypeError, AccountResolutionError) as e:
        problem = str(e)
        return {
            **answer,
            "success": False,
            "error": problem,
            "signed_out": problem in (SIGNED_OUT, KEY_REFUSED),
        }, ""
