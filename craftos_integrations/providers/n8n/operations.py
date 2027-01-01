"""n8n operations: schemas over N8nClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Making and changing credentials: they hold secrets, which the user types into
  n8n's own page. The list gives its address.
- Inviting and removing users, roles, single sign-on, LDAP, log streaming, rate
  limits, policies and packages: administration a person does.
- Source control and promotion between servers: a release step for owners.
- Custom fields, skills, AI preferences and test runs: rare, and new.
- Building n8n AI agents: designed on screen; asking them is covered.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_WORKFLOW = _p("string", "Workflow name, link or id.", "New orders to Slack", True)
_EXECUTION = _p("string", "Execution id.", "1042", True)
_TAG = _p("string", "Tag name or id.", "live", True)
_PROJECT = _p("string", "Project name or id.", "Marketing", True)
_CREDENTIAL = _p("string", "Credential id.", "R2DjclaysHbqn778", True)
_TABLE = _p("string", "Data table name or id.", "customers", True)
_HOLDER = _p("string", 'A project, or "personal": the own one.', "personal", True)
_AGENT = _p("string", "Agent id.", "8hUq3bXyZ0aTnQ1c", True)
_IN_PROJECT = _p("string", "Project; the personal one when left out.", "Marketing")
_NEXT = _p("string", "next from the previous answer.", "")
_LIMIT = _p("integer", "Results to return (max 250).", 50)
_SINCE = _p("string", "Date or time.", "2027-01-08")
_UNTIL = _p("string", "Date (included) or time.", "2027-01-15")
_NODES = {
    "nodes": [
        {
            "id": "a1",
            "name": "Webhook",
            "type": "n8n-nodes-base.webhook",
            "typeVersion": 2,
            "position": [0, 0],
            "parameters": {"path": "orders", "httpMethod": "POST"},
        }
    ],
    "connections": {},
}
_DEFINITION = "n8n workflow JSON: the object, or the path of a .json file."
_WHERE = (
    "Column and value. For more: "
    '{"visits": {">": 3}, "name": {"like": "%ada%"}}. All must match.'
)

WORKFLOWS = "n8n_workflows"
EXECUTIONS = "n8n_executions"
TAGS = "n8n_tags"
VARIABLES = "n8n_variables"
CREDENTIALS = "n8n_credentials"
PROJECTS = "n8n_projects"
TABLES = "n8n_data_tables"
AGENTS = "n8n_ai_agents"
SERVER = "n8n_server"
MAIN = "n8n"


def _workflows() -> List[Operation]:
    return [
        client_op(
            "list_n8n_workflows",
            "list_workflows",
            description="List or find workflows by name, tag, project or state.",
            tags=(WORKFLOWS, MAIN),
            input_schema={
                "words": _p("string", "Part of the name.", "orders"),
                "active": _p("boolean", "Only those that are on, or off.", True),
                "tag": _p("string", "Tag name.", "live"),
                "project": _p("string", "Project name or id.", "Marketing"),
                "limit": _LIMIT,
                "cursor": _NEXT,
            },
        ),
        client_op(
            "get_n8n_workflow",
            "get_workflow",
            description=(
                "Get a workflow: nodes, what starts it, webhook addresses, or its full "
                "definition."
            ),
            tags=(WORKFLOWS, MAIN),
            local_paths=("save_to",),
            input_schema={
                "workflow": _WORKFLOW,
                "whole": _p("boolean", "The full definition, to change it.", False),
                "save_to": _p(
                    "string", "Folder: saves it as .json.", "C:/Users/me/Desktop"
                ),
            },
        ),
        client_op(
            "run_n8n_workflow",
            "run_workflow",
            description=(
                "Start a workflow through its webhook or chat and return its answer."
            ),
            tags=(WORKFLOWS, EXECUTIONS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "data": _p("object", "What the webhook gets.", {"city": "Osaka"}),
                "message": _p("string", "Text for a chat workflow.", "Any news?"),
                "session": _p("string", "Goes on with this chat.", "craftbot-1"),
                "node": _p("string", "Which start node, if several.", "Webhook"),
                "headers": _p(
                    "object", "Sign-in that the webhook asks for.", {"X-Key": "abc"}
                ),
                "wait_seconds": _p("integer", "Wait for the answer (max 600).", 120),
            },
        ),
        client_op(
            "create_n8n_workflow",
            "create_workflow",
            description="Create a workflow from n8n JSON. It is off at first.",
            tags=(WORKFLOWS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _p("object", _DEFINITION, _NODES, True),
                "name": _p("string", "Name.", "New orders to Slack"),
                "project": _IN_PROJECT,
            },
        ),
        client_op(
            "update_n8n_workflow",
            "update_workflow",
            description="Change a workflow's nodes, name or settings.",
            tags=(WORKFLOWS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "definition": _p(
                    "object", f"{_DEFINITION} Replaces all nodes.", _NODES
                ),
                "name": _p("string", "New name.", "Orders to Slack"),
                "settings": _p(
                    "object",
                    "timezone, errorWorkflow, executionTimeout...",
                    {"timezone": "Asia/Tokyo"},
                ),
                "only_draft": _p(
                    "boolean", "Do not run the new version yet (n8n 2).", False
                ),
            },
        ),
        client_op(
            "set_n8n_workflow_active",
            "set_workflow_active",
            description="Turn a workflow on (publish it) or off.",
            tags=(WORKFLOWS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "active": _p("boolean", "false turns it off.", True),
            },
        ),
        client_op(
            "copy_n8n_workflow",
            "copy_workflow",
            description="Copy a workflow. The copy is off and has its own webhooks.",
            tags=(WORKFLOWS,),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "name": _p("string", "Name of the copy.", "Orders (test)", True),
                "project": _IN_PROJECT,
            },
        ),
        client_op(
            "set_n8n_workflow_archived",
            "set_workflow_archived",
            description="Archive a workflow, or bring it back.",
            tags=(WORKFLOWS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "archived": _p("boolean", "false brings it back.", True),
            },
        ),
        client_op(
            "delete_n8n_workflow",
            "delete_workflow",
            description="Delete a workflow with its history for good.",
            tags=(WORKFLOWS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"workflow": _WORKFLOW},
        ),
        client_op(
            "list_n8n_versions",
            "list_versions",
            description="List the saved versions of a workflow.",
            tags=(WORKFLOWS,),
            input_schema={"workflow": _WORKFLOW, "limit": _LIMIT},
        ),
        client_op(
            "restore_n8n_version",
            "restore_version",
            description="Put a workflow back to an older version.",
            tags=(WORKFLOWS,),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "version_id": _p(
                    "string",
                    "versionId from list_n8n_versions.",
                    "7c6b9e3f-8d4a-4b2c-9f1e-6a5d3b8c7e2f",
                    True,
                ),
            },
        ),
        client_op(
            "get_n8n_dependencies",
            "get_dependencies",
            description="Show what a workflow uses and which workflows use it.",
            tags=(WORKFLOWS,),
            input_schema={"workflow": _WORKFLOW},
        ),
    ]


def _executions() -> List[Operation]:
    return [
        client_op(
            "list_n8n_executions",
            "list_executions",
            description="List executions by workflow, status or date, newest first.",
            tags=(EXECUTIONS, MAIN),
            input_schema={
                "workflow": _p("string", "Workflow name or id.", "New orders to Slack"),
                "status": _p(
                    "string",
                    "error, success, running, waiting, canceled or crashed.",
                    "error",
                ),
                "since": _SINCE,
                "until": _UNTIL,
                "limit": _LIMIT,
                "cursor": _NEXT,
            },
        ),
        client_op(
            "get_n8n_execution",
            "get_execution",
            description="Get an execution: each node, the error, and the output.",
            tags=(EXECUTIONS, MAIN),
            input_schema={
                "execution_id": _EXECUTION,
                "items": _p("integer", "Output items to show (max 100).", 5),
            },
        ),
        client_op(
            "retry_n8n_execution",
            "retry_execution",
            description="Run a failed execution again from the node that failed.",
            tags=(EXECUTIONS, MAIN),
            parallelizable=False,
            input_schema={
                "execution_id": _EXECUTION,
                "newest_version": _p(
                    "boolean", "false: the version from back then.", True
                ),
            },
        ),
        client_op(
            "stop_n8n_execution",
            "stop_execution",
            description="Stop a running execution.",
            tags=(EXECUTIONS, MAIN),
            parallelizable=False,
            input_schema={"execution_id": _EXECUTION},
        ),
        client_op(
            "stop_n8n_executions",
            "stop_executions",
            description="Stop all running executions, of one workflow or of all.",
            tags=(EXECUTIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "workflow": _p("string", "Only this workflow.", "New orders to Slack"),
                "waiting_too": _p("boolean", "Also those that wait.", False),
            },
        ),
        client_op(
            "delete_n8n_execution",
            "delete_execution",
            description="Delete an execution from the history.",
            tags=(EXECUTIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={"execution_id": _EXECUTION},
        ),
    ]


def _tags() -> List[Operation]:
    return [
        client_op(
            "list_n8n_tags",
            "list_tags",
            description="List the workflow tags.",
            tags=(TAGS,),
            input_schema={},
        ),
        client_op(
            "create_n8n_tag",
            "create_tag",
            description="Create a workflow tag.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={"name": _p("string", "Name.", "live", True)},
        ),
        client_op(
            "rename_n8n_tag",
            "rename_tag",
            description="Rename a workflow tag.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={
                "tag": _TAG,
                "name": _p("string", "New name.", "production", True),
            },
        ),
        client_op(
            "delete_n8n_tag",
            "delete_tag",
            description="Delete a workflow tag.",
            tags=(TAGS,),
            parallelizable=False,
            destructive=True,
            input_schema={"tag": _TAG},
        ),
        client_op(
            "set_n8n_workflow_tags",
            "set_workflow_tags",
            description="Put tags on a workflow, or take them off.",
            tags=(TAGS, MAIN),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "add": _p("array", "Tag names; new ones are made.", ["live"]),
                "remove": _p("array", "Tag names.", ["draft"]),
            },
        ),
    ]


def _variables() -> List[Operation]:
    return [
        client_op(
            "list_n8n_variables",
            "list_variables",
            description="List the variables that workflows can use.",
            tags=(VARIABLES,),
            input_schema={},
        ),
        client_op(
            "set_n8n_variable",
            "set_variable",
            description="Create a variable, or change its value.",
            tags=(VARIABLES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "vat_rate", True),
                "value": _p("string", "Value.", "0.1", True),
                "project": _p("string", "Only for this project.", "Marketing"),
            },
        ),
        client_op(
            "delete_n8n_variable",
            "delete_variable",
            description="Delete a variable. Workflows that use it get no value.",
            tags=(VARIABLES,),
            parallelizable=False,
            destructive=True,
            input_schema={"name": _p("string", "Name or id.", "vat_rate", True)},
        ),
    ]


def _credentials() -> List[Operation]:
    return [
        client_op(
            "list_n8n_credentials",
            "list_credentials",
            description=(
                "List saved credentials (no secrets), and the page to add one."
            ),
            tags=(CREDENTIALS, MAIN),
            input_schema={},
        ),
        client_op(
            "test_n8n_credential",
            "test_credential",
            description="Check whether a credential still works.",
            tags=(CREDENTIALS,),
            input_schema={"credential_id": _CREDENTIAL},
        ),
        client_op(
            "delete_n8n_credential",
            "delete_credential",
            description="Delete a credential. Workflows that use it stop working.",
            tags=(CREDENTIALS,),
            parallelizable=False,
            destructive=True,
            input_schema={"credential_id": _CREDENTIAL},
        ),
    ]


def _projects() -> List[Operation]:
    folder = _p("string", "Folder name or id.", "Campaigns", True)
    return [
        client_op(
            "list_n8n_projects",
            "list_projects",
            description="List the projects.",
            tags=(PROJECTS, MAIN),
            input_schema={},
        ),
        client_op(
            "create_n8n_project",
            "create_project",
            description="Create a project.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={"name": _p("string", "Name.", "Marketing", True)},
        ),
        client_op(
            "rename_n8n_project",
            "rename_project",
            description="Rename a project.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "New name.", "Growth", True),
            },
        ),
        client_op(
            "delete_n8n_project",
            "delete_project",
            description="Delete a project with its workflows and credentials.",
            tags=(PROJECTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT},
        ),
        client_op(
            "list_n8n_folders",
            "list_folders",
            description="List the folders of a project.",
            tags=(PROJECTS,),
            input_schema={"project": _HOLDER},
        ),
        client_op(
            "create_n8n_folder",
            "create_folder",
            description="Create a folder in a project.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _HOLDER,
                "name": _p("string", "Name.", "Campaigns", True),
                "inside": _p("string", "Parent folder.", "2027"),
            },
        ),
        client_op(
            "delete_n8n_folder",
            "delete_folder",
            description=(
                "Delete a folder. Its workflows are archived unless move_to is given."
            ),
            tags=(PROJECTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "project": _HOLDER,
                "folder": folder,
                "move_to": _p("string", "Folder for its workflows.", "2027"),
            },
        ),
        client_op(
            "move_n8n_workflow",
            "move_workflow",
            description="Move a workflow to a project or into a folder of it.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "workflow": _WORKFLOW,
                "project": _HOLDER,
                "folder": _p("string", "Folder name or id.", "Campaigns"),
            },
        ),
    ]


def _tables() -> List[Operation]:
    columns = {"email": "string", "visits": "number"}
    row = {"email": "ada@acme.com", "visits": 3}
    return [
        client_op(
            "list_n8n_tables",
            "list_tables",
            description="List the data tables with their columns.",
            tags=(TABLES, MAIN),
            input_schema={},
        ),
        client_op(
            "create_n8n_table",
            "create_table",
            description="Create a data table.",
            tags=(TABLES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "customers", True),
                "columns": _p(
                    "object",
                    "Name and type: string, number, boolean, date.",
                    columns,
                    True,
                ),
                "project": _IN_PROJECT,
            },
        ),
        client_op(
            "update_n8n_table",
            "update_table",
            description="Rename a data table, or add columns.",
            tags=(TABLES,),
            parallelizable=False,
            input_schema={
                "table": _TABLE,
                "name": _p("string", "New name.", "clients"),
                "add_columns": _p("object", "Name and type.", {"city": "string"}),
            },
        ),
        client_op(
            "delete_n8n_table",
            "delete_table",
            description="Delete a data table with all its rows.",
            tags=(TABLES,),
            parallelizable=False,
            destructive=True,
            input_schema={"table": _TABLE},
        ),
        client_op(
            "list_n8n_rows",
            "list_rows",
            description="Read or find rows of a data table.",
            tags=(TABLES, MAIN),
            input_schema={
                "table": _TABLE,
                "where": _p("object", _WHERE, {"email": "ada@acme.com"}),
                "words": _p("string", "Words in any text column.", "ada"),
                "sort": _p("string", "Column and asc or desc.", "createdAt:desc"),
                "limit": _p("integer", "Rows to return (max 1000).", 50),
                "cursor": _NEXT,
            },
        ),
        client_op(
            "add_n8n_rows",
            "add_rows",
            description="Add rows to a data table.",
            tags=(TABLES, MAIN),
            parallelizable=False,
            input_schema={
                "table": _TABLE,
                "rows": _p("array", "Column names and values.", [row], True, "object"),
            },
        ),
        client_op(
            "update_n8n_rows",
            "update_rows",
            description="Change the rows that match, or add one when none does.",
            tags=(TABLES, MAIN),
            parallelizable=False,
            input_schema={
                "table": _TABLE,
                "where": _p("object", _WHERE, {"email": "ada@acme.com"}, True),
                "data": _p("object", "New values.", {"visits": 4}, True),
                "or_add": _p("boolean", "Add a row when none matches.", False),
            },
        ),
        client_op(
            "delete_n8n_rows",
            "delete_rows",
            description="Delete the rows that match.",
            tags=(TABLES, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "table": _TABLE,
                "where": _p("object", _WHERE, {"email": "ada@acme.com"}),
                "all_of_them": _p("boolean", "true instead of where: all rows.", False),
            },
        ),
    ]


def _agents() -> List[Operation]:
    return [
        client_op(
            "list_n8n_ai_agents",
            "list_ai_agents",
            description="List the AI agents built in n8n.",
            tags=(AGENTS,),
            input_schema={},
        ),
        client_op(
            "ask_n8n_ai_agent",
            "ask_ai_agent",
            description="Send a message to an n8n AI agent and return its answer.",
            tags=(AGENTS,),
            parallelizable=False,
            input_schema={
                "agent_id": _AGENT,
                "message": _p("string", "Message.", "Sum up today's tickets", True),
                "session": _p("string", "Goes on with this session.", "s-12"),
            },
        ),
        client_op(
            "list_n8n_ai_agent_runs",
            "list_ai_agent_runs",
            description="List the runs of an n8n AI agent, newest first.",
            tags=(AGENTS,),
            input_schema={"agent_id": _AGENT, "limit": _LIMIT},
        ),
    ]


def _server() -> List[Operation]:
    return [
        client_op(
            "get_n8n_account",
            "get_account",
            description="Show the n8n server, the user, and what the API key may do.",
            tags=(SERVER, MAIN),
            input_schema={},
        ),
        client_op(
            "get_n8n_insights",
            "get_insights",
            description="Executions, failures, run time and time saved over a period.",
            tags=(SERVER, MAIN),
            input_schema={
                "since": _p("string", "Date. Default: 7 days ago.", "2027-01-01"),
                "until": _UNTIL,
                "project": _p("string", "Only this project.", "Marketing"),
            },
        ),
        client_op(
            "run_n8n_audit",
            "run_audit",
            description="Let n8n check the server for security risks.",
            tags=(SERVER,),
            input_schema={
                "categories": _p(
                    "array",
                    "credentials, database, nodes, filesystem, instance. Default: all.",
                    ["credentials"],
                )
            },
        ),
        client_op(
            "list_n8n_users",
            "list_users",
            description="List the users of the server. Only for its owner.",
            tags=(SERVER,),
            input_schema={"limit": _p("integer", "Results to return.", 100)},
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_workflows(),
        *_executions(),
        *_tags(),
        *_variables(),
        *_credentials(),
        *_projects(),
        *_tables(),
        *_agents(),
        *_server(),
    ]
