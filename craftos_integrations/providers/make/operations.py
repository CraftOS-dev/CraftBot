"""Make operations: schemas over MakeClient.

No operation declares an ``account`` input: the host injects it. Every one
that needs a team takes an optional ``team``.

Left out on purpose:

- People, roles, invitations, billing, plans, single sign-on, audit logs and
  feature controls: administration a person does.
- Building custom apps (SDK), custom functions, on-premise agents, devices and
  private spaces: made once, by developers, on screen.
- Typing the secrets of a connection or a key: the user does that on a page at
  Make, opened with ``request_make_connection``.
- Event subscriptions: they need a public address.
- Creating Make AI agents: designed on screen; running them is covered.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_T = {"team": _p("string", "Team name, when not the usual one.", "Marketing")}
_SCENARIO = _p("string", "Scenario name, id or link.", "New orders to Slack", True)
_SCENARIOS = _p("array", "Scenario names or ids.", ["New orders to Slack"], True)
_RUN = _p("string", "Run id.", "cc1c49323b344687a324888762206003", True)
_STORE = _p("string", "Data store name or id.", "Customers", True)
_STRUCTURE = _p("string", "Data structure name or id.", "Customers", True)
_WEBHOOK = _p("string", "Webhook name, id or address.", "New order", True)
_CONNECTION = _p("string", "Connection id.", "4822", True)
_FOLDER = _p("string", "Folder name, path or id.", "Marketing", True)
_AGENT = _p("string", "Agent id.", "6f2a1c1e-5b0f-4a55-9d9e-0f0f1c2d3e4f", True)
_LIMIT = _p("integer", "Results to return (max 100).", 50)
_NEXT = _p("integer", "next_page from the previous answer.", 0)
_SINCE = _p("string", "Date or time.", "2027-01-08")
_UNTIL = _p("string", "Date (included) or time.", "2027-01-15")
_STATUS = _p("string", "success, warning or error.", "error")
_USED = _p("boolean", "Also when scenarios still use it.", False)
_ALL = _p("boolean", "true instead of a list: all of them.", False)
_WHOLE = _p("boolean", "The organization instead of the team.", False)
_IDS = _p(
    "array", "Ids from list_make_incomplete_runs.", ["a07e16f2ad134bf49cf83a00aa95c0a5"]
)
_SCHEDULE = _p(
    "object",
    'type: "on-demand", "indefinitely" (with interval in seconds), "immediately" '
    '(webhooks), "once" (date), "daily" (time), "weekly" (days 1-7, time) or '
    '"monthly" (days, time).',
    {"type": "indefinitely", "interval": 900},
)
_BLUEPRINT = "Make blueprint: the object, or the path of a .json file."
_DESIGN = {
    "name": "New orders to Slack",
    "flow": [
        {
            "id": 1,
            "module": "http:ActionSendData",
            "version": 3,
            "parameters": {},
            "mapper": {"url": "https://example.com", "method": "get"},
        }
    ],
    "metadata": {"version": 1},
}
_FIELDS = (
    "Fields: name and type (text, number, boolean, date, collection), and required "
    "when it must be there."
)
_FIELD_LIST = [
    {"name": "email", "type": "text", "required": True},
    {"name": "visits", "type": "number"},
]

SCENARIOS = "make_scenarios"
FOLDERS = "make_folders"
RUNS = "make_runs"
DATA = "make_data"
WEBHOOKS = "make_webhooks"
CONNECTIONS = "make_connections"
TEMPLATES = "make_templates"
ACCOUNT = "make_account"
AGENTS = "make_ai_agents"
MAIN = "make"


def _scenarios() -> List[Operation]:
    return [
        client_op(
            "list_make_scenarios",
            "list_scenarios",
            description=(
                "List or find scenarios by name, folder, label or whether they are on."
            ),
            tags=(SCENARIOS, MAIN),
            input_schema={
                "words": _p("string", "Part of the name.", "orders"),
                "active": _p("boolean", "Only those that are on, or off.", True),
                "folder": _p("string", "Folder name, path or id.", "Marketing"),
                "label": _p("string", "Label name or id.", "Live"),
                "in_trash": _p("boolean", "Show the trash instead.", False),
                **_T,
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_make_scenario",
            "get_scenario",
            description=(
                "Get a scenario: schedule, apps, the inputs it asks for, and its "
                "webhook address."
            ),
            tags=(SCENARIOS, MAIN),
            input_schema={"scenario": _SCENARIO, **_T},
        ),
        client_op(
            "run_make_scenario",
            "run_scenario",
            description="Run a scenario now, with inputs, and return its outputs.",
            tags=(SCENARIOS, RUNS, MAIN),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "inputs": _p("object", "Input names and values.", {"city": "Osaka"}),
                "wait_seconds": _p(
                    "integer", "Wait for the end (max 600). 0 does not wait.", 120
                ),
                **_T,
            },
        ),
        client_op(
            "create_make_scenario",
            "create_scenario",
            description="Create a scenario from a blueprint. It is off at first.",
            tags=(SCENARIOS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "New orders to Slack", True),
                "blueprint": _p("object", _BLUEPRINT, _DESIGN, True),
                "schedule": _SCHEDULE,
                "folder": _p("string", "Folder name, path or id.", "Marketing"),
                "description": _p("string", "What it does.", "Posts each new order"),
                **_T,
            },
        ),
        client_op(
            "update_make_scenario",
            "update_scenario",
            description="Change a scenario's name, blueprint or schedule.",
            tags=(SCENARIOS, MAIN),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "name": _p("string", "New name.", "Orders to Slack"),
                "blueprint": _p(
                    "object", f"{_BLUEPRINT} Replaces all modules.", _DESIGN
                ),
                "schedule": _SCHEDULE,
                **_T,
            },
        ),
        client_op(
            "set_make_scenario_active",
            "set_scenario_active",
            description="Turn a scenario on or off.",
            tags=(SCENARIOS, MAIN),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "active": _p("boolean", "false turns it off.", True),
                **_T,
            },
        ),
        client_op(
            "copy_make_scenario",
            "copy_scenario",
            description="Copy a scenario, also to another team.",
            tags=(SCENARIOS,),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "name": _p(
                    "string", "Name of the copy.", "Orders to Slack (test)", True
                ),
                "keep_state": _p("boolean", "Go on where the first one is.", False),
                "to_team": _p("string", "Another team.", "Sales"),
                "replace": _p(
                    "object",
                    "Old to new ids for another team, by connections, keys, webhooks, "
                    "devices, data_structures or data_stores.",
                    {"connections": {"4822": 5120}},
                ),
                **_T,
            },
        ),
        client_op(
            "delete_make_scenario",
            "delete_scenario",
            description="Move a scenario to the trash. It stops, and stays 30 days.",
            tags=(SCENARIOS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"scenario": _SCENARIO, **_T},
        ),
        client_op(
            "restore_make_scenario",
            "restore_scenario",
            description="Take a scenario back out of the trash.",
            tags=(SCENARIOS, MAIN),
            parallelizable=False,
            input_schema={"scenario": _SCENARIO, **_T},
        ),
        client_op(
            "get_make_blueprint",
            "get_blueprint",
            description="Get a scenario's blueprint: all modules and their settings.",
            tags=(SCENARIOS, MAIN),
            local_paths=("save_to",),
            input_schema={
                "scenario": _SCENARIO,
                "version": _p("integer", "An older version.", 12),
                "save_to": _p(
                    "string", "Folder: saves it there.", "C:/Users/me/Downloads"
                ),
                **_T,
            },
        ),
        client_op(
            "list_make_blueprint_versions",
            "list_blueprint_versions",
            description="List the versions of a scenario from the last 60 days.",
            tags=(SCENARIOS,),
            input_schema={"scenario": _SCENARIO, **_T},
        ),
        client_op(
            "check_make_blueprint",
            "check_blueprint",
            description="Check a blueprint for mistakes without saving it.",
            tags=(SCENARIOS, MAIN),
            input_schema={
                "blueprint": _p("object", _BLUEPRINT, _DESIGN, True),
                "scenario": _p(
                    "string", "The scenario it is for.", "New orders to Slack"
                ),
                **_T,
            },
        ),
        client_op(
            "set_make_scenario_inputs",
            "set_scenario_inputs",
            description=(
                "Set which inputs an on-demand scenario asks for. Replaces the list."
            ),
            tags=(SCENARIOS,),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "inputs": _p(
                    "array", _FIELDS, [{"name": "city", "type": "text"}], True, "object"
                ),
                "outputs": _p(
                    "array",
                    "Same form.",
                    [{"name": "weather", "type": "text"}],
                    items="object",
                ),
                **_T,
            },
        ),
    ]


def _folders() -> List[Operation]:
    return [
        client_op(
            "list_make_folders",
            "list_folders",
            description="List the scenario folders of a team.",
            tags=(FOLDERS,),
            input_schema={**_T},
        ),
        client_op(
            "create_make_folder",
            "create_folder",
            description="Create a scenario folder.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Campaigns", True),
                "inside": _p("string", "Parent folder.", "Marketing"),
                **_T,
            },
        ),
        client_op(
            "update_make_folder",
            "update_folder",
            description="Rename a scenario folder, or move it.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "folder": _FOLDER,
                "name": _p("string", "New name.", "Campaigns 2027"),
                "inside": _p("string", 'New parent folder. "none" is the top.', "none"),
                **_T,
            },
        ),
        client_op(
            "delete_make_folder",
            "delete_folder",
            description="Delete a scenario folder. Its scenarios stay.",
            tags=(FOLDERS,),
            parallelizable=False,
            destructive=True,
            input_schema={"folder": _FOLDER, **_T},
        ),
        client_op(
            "move_make_scenarios",
            "move_scenarios",
            description="Move scenarios into a folder.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "scenarios": _SCENARIOS,
                "folder": _p(
                    "string", 'Folder. "none" takes them out.', "Marketing", True
                ),
                **_T,
            },
        ),
        client_op(
            "list_make_labels",
            "list_labels",
            description="List the scenario labels of a team.",
            tags=(FOLDERS,),
            input_schema={**_T},
        ),
        client_op(
            "create_make_label",
            "create_label",
            description="Create a scenario label.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Live", True),
                "color": _p(
                    "string",
                    "white, neutral, brand, info, success, warning, danger or pink.",
                    "success",
                ),
                "description": _p("string", "Meaning.", "In daily use"),
                **_T,
            },
        ),
        client_op(
            "delete_make_label",
            "delete_label",
            description="Delete a scenario label.",
            tags=(FOLDERS,),
            parallelizable=False,
            destructive=True,
            input_schema={"label": _p("string", "Name or id.", "Live", True), **_T},
        ),
        client_op(
            "set_make_scenario_labels",
            "set_scenario_labels",
            description="Put labels on scenarios, or take them off.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "scenarios": _SCENARIOS,
                "add": _p("array", "Label names.", ["Live"]),
                "remove": _p("array", "Label names.", ["Draft"]),
                **_T,
            },
        ),
    ]


def _runs() -> List[Operation]:
    return [
        client_op(
            "list_make_runs",
            "list_runs",
            description="List past runs of one scenario, newest first.",
            tags=(RUNS, MAIN),
            input_schema={
                "scenario": _SCENARIO,
                "status": _STATUS,
                "since": _SINCE,
                "until": _UNTIL,
                "limit": _LIMIT,
                "page": _NEXT,
                **_T,
            },
        ),
        client_op(
            "find_make_runs",
            "find_runs",
            description=(
                "Find runs over all scenarios by status, date or words in the error."
            ),
            tags=(RUNS, MAIN),
            input_schema={
                "error_words": _p("string", "Part of the error.", "Invalid token"),
                "status": _STATUS,
                "since": _p("string", "Date. Default: 7 days ago.", "2027-01-08"),
                "until": _UNTIL,
                "whole_organization": _WHOLE,
                "limit": _p("integer", "Results to return (max 500).", 50),
                "page": _NEXT,
                **_T,
            },
        ),
        client_op(
            "get_make_run",
            "get_run",
            description="Get a run: status, outputs, or the error and its module.",
            tags=(RUNS, MAIN),
            input_schema={
                "scenario": _SCENARIO,
                "run_id": _RUN,
                "wait_seconds": _p("integer", "Wait for the end (max 600).", 60),
                **_T,
            },
        ),
        client_op(
            "replay_make_runs",
            "replay_runs",
            description="Run past runs again with the same data.",
            tags=(RUNS,),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "run_ids": _p(
                    "array",
                    "Run ids (max 100).",
                    ["cc1c49323b344687a324888762206003"],
                    True,
                ),
                **_T,
            },
        ),
        client_op(
            "stop_make_run",
            "stop_run",
            description="Stop a run.",
            tags=(RUNS,),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "run_id": _RUN,
                "at_once": _p("boolean", "Do not wait for the module at work.", False),
                **_T,
            },
        ),
        client_op(
            "list_make_incomplete_runs",
            "list_incomplete_runs",
            description="List runs of a scenario that stopped at an error and wait.",
            tags=(RUNS,),
            input_schema={
                "scenario": _SCENARIO,
                "status": _p(
                    "string",
                    "unresolved, scheduled, inprogress or resolved.",
                    "unresolved",
                ),
                **_T,
            },
        ),
        client_op(
            "get_make_incomplete_run",
            "get_incomplete_run",
            description="Get an incomplete run with the data it stopped at.",
            tags=(RUNS,),
            input_schema={
                "incomplete_id": _p(
                    "string", "Its id.", "a07e16f2ad134bf49cf83a00aa95c0a5", True
                )
            },
        ),
        client_op(
            "retry_make_incomplete_runs",
            "retry_incomplete_runs",
            description="Let incomplete runs go on from where they stopped.",
            tags=(RUNS,),
            parallelizable=False,
            input_schema={
                "scenario": _SCENARIO,
                "ids": _IDS,
                "all_of_them": _ALL,
                **_T,
            },
        ),
        client_op(
            "delete_make_incomplete_runs",
            "delete_incomplete_runs",
            description="Delete incomplete runs. Their data is lost.",
            tags=(RUNS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "scenario": _SCENARIO,
                "ids": _IDS,
                "all_of_them": _ALL,
                **_T,
            },
        ),
    ]


def _data() -> List[Operation]:
    record = {"email": "ada@acme.com", "visits": 3}
    return [
        client_op(
            "list_make_data_stores",
            "list_data_stores",
            description="List the data stores of a team.",
            tags=(DATA, MAIN),
            input_schema={**_T},
        ),
        client_op(
            "create_make_data_store",
            "create_data_store",
            description="Create a data store with its fields.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Customers", True),
                "fields": _p("array", _FIELDS, _FIELD_LIST, True, "object"),
                "size_mb": _p("integer", "Size. The plan limits the sum.", 1),
                **_T,
            },
        ),
        client_op(
            "update_make_data_store",
            "update_data_store",
            description="Rename a data store, or change its size.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                "store": _STORE,
                "name": _p("string", "New name.", "Clients"),
                "size_mb": _p("integer", "New size.", 5),
                **_T,
            },
        ),
        client_op(
            "delete_make_data_store",
            "delete_data_store",
            description="Delete a data store with all its records.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={"store": _STORE, "even_if_used": _USED, **_T},
        ),
        client_op(
            "list_make_records",
            "list_records",
            description="Read the records of a data store.",
            tags=(DATA, MAIN),
            input_schema={"store": _STORE, "limit": _LIMIT, "page": _NEXT, **_T},
        ),
        client_op(
            "add_make_record",
            "add_record",
            description="Add a record to a data store.",
            tags=(DATA, MAIN),
            parallelizable=False,
            input_schema={
                "store": _STORE,
                "data": _p("object", "Field names and values.", record, True),
                "key": _p("string", "Key. Make chooses one when left out.", "ada"),
                **_T,
            },
        ),
        client_op(
            "update_make_record",
            "update_record",
            description="Change fields of a data store record.",
            tags=(DATA, MAIN),
            parallelizable=False,
            input_schema={
                "store": _STORE,
                "key": _p("string", "Its key.", "ada", True),
                "data": _p("object", "Field names and values.", {"visits": 4}, True),
                "replace": _p("boolean", "Empty the other fields.", False),
                **_T,
            },
        ),
        client_op(
            "delete_make_records",
            "delete_records",
            description="Delete records of a data store.",
            tags=(DATA, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "store": _STORE,
                "keys": _p("array", "Keys.", ["ada"]),
                "all_of_them": _ALL,
                **_T,
            },
        ),
        client_op(
            "list_make_data_structures",
            "list_data_structures",
            description="List the data structures of a team with their fields.",
            tags=(DATA,),
            input_schema={**_T},
        ),
        client_op(
            "create_make_data_structure",
            "create_data_structure",
            description="Create a data structure for modules or data stores.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Order", True),
                "fields": _p("array", _FIELDS, _FIELD_LIST, True, "object"),
                "strict": _p("boolean", "Refuse fields that are not listed.", False),
                **_T,
            },
        ),
        client_op(
            "update_make_data_structure",
            "update_data_structure",
            description="Change a data structure's name or fields.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                "structure": _STRUCTURE,
                "name": _p("string", "New name.", "Order 2027"),
                "fields": _p(
                    "array",
                    f"{_FIELDS} Replaces the list.",
                    _FIELD_LIST,
                    items="object",
                ),
                "strict": _p("boolean", "Refuse fields that are not listed.", False),
                **_T,
            },
        ),
        client_op(
            "delete_make_data_structure",
            "delete_data_structure",
            description="Delete a data structure.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={"structure": _STRUCTURE, "even_if_used": _USED, **_T},
        ),
    ]


def _webhooks() -> List[Operation]:
    return [
        client_op(
            "list_make_webhooks",
            "list_webhooks",
            description="List webhooks and mailhooks with their addresses.",
            tags=(WEBHOOKS, MAIN),
            input_schema={
                "unused_only": _p("boolean", "Only those without a scenario.", False),
                **_T,
            },
        ),
        client_op(
            "get_make_webhook",
            "get_webhook",
            description="Get a webhook with the fields it knows and what waits in it.",
            tags=(WEBHOOKS,),
            input_schema={"webhook": _WEBHOOK, **_T},
        ),
        client_op(
            "create_make_webhook",
            "create_webhook",
            description="Create a webhook or mailhook and return its address.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "New order", True),
                "kind": _p("string", "webhook (default) or mailhook.", "webhook"),
                "with_headers": _p("boolean", "Also pass on the headers.", False),
                "with_method": _p("boolean", "Also pass on the method.", False),
                "json_as_text": _p("boolean", "Pass on JSON as plain text.", False),
                **_T,
            },
        ),
        client_op(
            "update_make_webhook",
            "update_webhook",
            description="Rename a webhook, or switch it on or off.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            input_schema={
                "webhook": _WEBHOOK,
                "name": _p("string", "New name.", "New shop order"),
                "enabled": _p("boolean", "false switches it off.", True),
                **_T,
            },
        ),
        client_op(
            "delete_make_webhook",
            "delete_webhook",
            description="Delete a webhook. Its address stops working.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={"webhook": _WEBHOOK, "even_if_used": _USED, **_T},
        ),
        client_op(
            "list_make_webhook_calls",
            "list_webhook_calls",
            description="List past calls of a webhook, or show what one of them sent.",
            tags=(WEBHOOKS,),
            input_schema={
                "webhook": _WEBHOOK,
                "call_id": _p("string", "Show this call.", "b8a1e7c4d2f04c5e"),
                "limit": _LIMIT,
                "page": _NEXT,
                **_T,
            },
        ),
        client_op(
            "delete_make_webhook_queue",
            "delete_webhook_queue",
            description="Delete waiting items of a webhook. They are never processed.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "webhook": _WEBHOOK,
                "ids": _p("array", "Ids from get_make_webhook.", ["b8a1e7c4d2f04c5e"]),
                "all_of_them": _ALL,
                **_T,
            },
        ),
    ]


def _connections() -> List[Operation]:
    return [
        client_op(
            "list_make_connections",
            "list_connections",
            description="List the app connections of a team and what uses them.",
            tags=(CONNECTIONS, MAIN),
            input_schema={**_T},
        ),
        client_op(
            "test_make_connection",
            "test_connection",
            description="Check whether a connection still works.",
            tags=(CONNECTIONS,),
            input_schema={"connection_id": _CONNECTION},
        ),
        client_op(
            "rename_make_connection",
            "rename_connection",
            description="Rename a connection.",
            tags=(CONNECTIONS,),
            parallelizable=False,
            input_schema={
                "connection_id": _CONNECTION,
                "name": _p("string", "New name.", "Shop Slack", True),
            },
        ),
        client_op(
            "delete_make_connection",
            "delete_connection",
            description="Delete a connection. Scenarios that use it stop working.",
            tags=(CONNECTIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={"connection_id": _CONNECTION, "even_if_used": _USED},
        ),
        client_op(
            "request_make_connection",
            "request_connection",
            description=(
                "Get a link where the user connects an app to Make. Returns the link."
            ),
            tags=(CONNECTIONS, MAIN),
            parallelizable=False,
            input_schema={
                "app": _p("string", "App name as in blueprints.", "slack", True),
                "name": _p("string", "Name of the connection.", "Shop Slack"),
                "modules": _p(
                    "array", "Only what these modules need.", ["CreateMessage"]
                ),
                **_T,
            },
        ),
        client_op(
            "list_make_connection_requests",
            "list_connection_requests",
            description="List connection links and whether the user has used them.",
            tags=(CONNECTIONS,),
            input_schema={**_T},
        ),
    ]


def _templates() -> List[Operation]:
    template = _p(
        "string", "url from find_make_templates.", "4912-orders-to-slack", True
    )
    return [
        client_op(
            "find_make_templates",
            "find_templates",
            description="Find ready-made scenarios by words or apps.",
            tags=(TEMPLATES, MAIN),
            input_schema={
                "words": _p("string", "Words in the name.", "orders"),
                "apps": _p("array", "App names.", ["shopify", "slack"]),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_make_template",
            "get_template",
            description="Get a template with its blueprint.",
            tags=(TEMPLATES,),
            input_schema={"template": template},
        ),
        client_op(
            "create_make_scenario_from_template",
            "create_scenario_from_template",
            description=(
                "Create a scenario from a template. Its connections must be set after."
            ),
            tags=(TEMPLATES, MAIN),
            parallelizable=False,
            input_schema={
                "template": template,
                "name": _p("string", "Name.", "Orders to Slack"),
                "schedule": _SCHEDULE,
                "folder": _p("string", "Folder name, path or id.", "Marketing"),
                **_T,
            },
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_make_account",
            "get_account",
            description="Show the signed-in user, their organizations and teams.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "get_make_usage",
            "get_usage",
            description=(
                "Operations, credits and data used in the last 30 days, by scenario, "
                "team or organization."
            ),
            tags=(ACCOUNT, MAIN),
            input_schema={
                "scenario": _p("string", "Only this scenario.", "New orders to Slack"),
                **_T,
                "whole_organization": _WHOLE,
            },
        ),
        client_op(
            "list_make_variables",
            "list_variables",
            description="List the variables that scenarios of a team can use.",
            tags=(ACCOUNT,),
            input_schema={"whole_organization": _WHOLE, **_T},
        ),
        client_op(
            "set_make_variable",
            "set_variable",
            description="Create a variable, or change its value.",
            tags=(ACCOUNT,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "vat_rate", True),
                "value": _p("string", "Value.", "0.1", True),
                "kind": _p(
                    "string",
                    "string (default), number, boolean or date (in ISO form).",
                    "number",
                ),
                "whole_organization": _WHOLE,
                **_T,
            },
        ),
        client_op(
            "delete_make_variable",
            "delete_variable",
            description="Delete a variable. Scenarios that use it get no value.",
            tags=(ACCOUNT,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "name": _p("string", "Name.", "vat_rate", True),
                "whole_organization": _WHOLE,
                **_T,
            },
        ),
    ]


def _agents() -> List[Operation]:
    return [
        client_op(
            "list_make_ai_agents",
            "list_ai_agents",
            description="List the AI agents built in Make.",
            tags=(AGENTS,),
            input_schema={**_T},
        ),
        client_op(
            "get_make_ai_agent",
            "get_ai_agent",
            description="Get a Make AI agent: its instructions, model and tools.",
            tags=(AGENTS,),
            input_schema={"agent_id": _AGENT, **_T},
        ),
        client_op(
            "ask_make_ai_agent",
            "ask_ai_agent",
            description="Send a message to a Make AI agent and return its answer.",
            tags=(AGENTS,),
            parallelizable=False,
            input_schema={
                "agent_id": _AGENT,
                "message": _p("string", "Message.", "Summarize today's orders", True),
                "thread_id": _p(
                    "string", "Goes on with this conversation.", "9f1c2d3e"
                ),
                **_T,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_scenarios(),
        *_folders(),
        *_runs(),
        *_data(),
        *_webhooks(),
        *_connections(),
        *_templates(),
        *_account(),
        *_agents(),
    ]
