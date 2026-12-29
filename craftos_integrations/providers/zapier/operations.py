"""Zapier operations: schemas over ZapierClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Classic Zaps as such: Zapier opens them only to its own editor. One can be
  imported as a new Zap.
- Feedback to Zapier, plan, members, tool bundles and server sharing:
  administration a person does.
- Custom code actions: they are not there for most accounts.
  ``call_zapier_tool`` reaches them where they are.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_APP = _p("string", "App, as list_zapier_actions names it.", "slack", True)
_ACTION = _p("string", "Action key from the list.", "channel_message", True)
_API = _p("string", "selected_api of the app from a list.", "SlackCLIAPI", True)
_TOOL = _p(
    "string", "tool_name of the action from the list.", "slack_send_message", True
)
_ZAP = _p("string", "Zap id from list_zapier_zaps.", "wf_01HZX3", True)
_DRAFT = _p("string", "Draft id.", "dr_01HZX3", True)
_SKILL = _p("string", "Exact name of the skill.", "daily standup", True)
_PAGE = _p("string", "Cursor from the previous page.", "")
_CONNECTION = _p("string", "Another connection than the usual one.", "12345678")
_INPUTS = _p("object", "Inputs.", {"name": "Ada"})
_RUN = {
    "app": _APP,
    "action": _ACTION,
    "instructions": _p(
        "string",
        "What to do, in words. It fills what params leaves out.",
        "Say that the build is done",
        True,
    ),
    "params": _p(
        "object",
        "Exact inputs from get_zapier_action.",
        {"channel": "C0123", "text": "Done"},
    ),
    "output": _p("string", "What you want back.", "only the link of the message"),
    "connection_id": _CONNECTION,
}

ACTIONS = "zapier_actions"
CONNECTIONS = "zapier_connections"
SKILLS = "zapier_skills"
ZAPS = "zapier_zaps"
DRAFTS = "zapier_drafts"
RUNS = "zapier_runs"
TRIGGERS = "zapier_triggers"
SERVER = "zapier_server"
MAIN = "zapier"


def _actions() -> List[Operation]:
    return [
        client_op(
            "list_zapier_actions",
            "list_actions",
            description=(
                "List the enabled actions, of all apps or one, with the names needed to "
                "run them. Call this first."
            ),
            tags=(ACTIONS, MAIN),
            input_schema={
                "app": _p("string", "Only this app.", "slack"),
                "action": _p("string", "Only this action key.", "channel_message"),
            },
        ),
        client_op(
            "get_zapier_action",
            "get_action",
            description="Get the inputs of one action before you run it.",
            tags=(ACTIONS, MAIN),
            input_schema={
                "tool_name": _TOOL,
                "params": _p(
                    "object",
                    "Inputs known already: some inputs depend on others.",
                    {"spreadsheet": "1AbC"},
                ),
            },
        ),
        client_op(
            "get_zapier_action_choices",
            "get_choices",
            description=(
                "List the values an input may have, such as channels, sheets or boards."
            ),
            tags=(ACTIONS, MAIN),
            input_schema={
                "tool_name": _TOOL,
                "field": _p("string", "The input.", "channel", True),
                "search": _p("string", "Part of the name.", "general"),
                "params": _p("object", "Inputs known already.", {"team": "T1"}),
                "connection_id": _CONNECTION,
                "page": _PAGE,
            },
        ),
        client_op(
            "run_zapier_search",
            "run_search",
            description="Run an action that only finds or reads something in an app.",
            tags=(ACTIONS, MAIN),
            input_schema=dict(_RUN),
        ),
        client_op(
            "run_zapier_action",
            "run_action",
            description=(
                "Run an action that creates, changes or sends something in an app."
            ),
            tags=(ACTIONS, MAIN),
            parallelizable=False,
            input_schema=dict(_RUN),
        ),
        client_op(
            "find_zapier_actions",
            "find_actions",
            description="Find apps and actions that can be enabled, among 10,000 apps.",
            tags=(ACTIONS, MAIN),
            input_schema={
                "app": _p("string", "App name. Omit for popular ones.", "airtable"),
                "action": _p("string", "Words of the action.", "create record"),
            },
        ),
        client_op(
            "enable_zapier_action",
            "enable_action",
            description="Enable one action of an app, or all of them.",
            tags=(ACTIONS, MAIN),
            parallelizable=False,
            input_schema={
                "app": _p("string", "App name.", "airtable", True),
                "action": _p("string", "Action key. Omit for all.", "create_record"),
            },
        ),
        client_op(
            "disable_zapier_action",
            "disable_action",
            description="Take one action of an app, or all of them, off the list.",
            tags=(ACTIONS,),
            parallelizable=False,
            input_schema={
                "app": _p("string", "App name.", "airtable", True),
                "action": _p("string", "Action key. Omit for all.", "create_record"),
            },
        ),
        client_op(
            "set_up_zapier_actions",
            "set_up",
            description="Enable the actions of all apps the user connected at Zapier.",
            tags=(ACTIONS,),
            parallelizable=False,
            input_schema={},
        ),
    ]


def _connections() -> List[Operation]:
    return [
        client_op(
            "list_zapier_connections",
            "list_connections",
            description="List the user's signed-in accounts of an app.",
            tags=(CONNECTIONS, MAIN),
            input_schema={
                "selected_api": _API,
                "include_shared": _p("boolean", "Also shared ones.", False),
                "limit": _p("integer", "Results to return (max 100).", 20),
                "page": _PAGE,
            },
        ),
        client_op(
            "connect_zapier_app",
            "connect_app",
            description="Get the page where the user signs in to an app for Zapier.",
            tags=(CONNECTIONS, MAIN),
            parallelizable=False,
            input_schema={"selected_api": _API},
        ),
        client_op(
            "set_zapier_default_connection",
            "set_default_connection",
            description="Choose which account of an app is used when none is named.",
            tags=(CONNECTIONS,),
            parallelizable=False,
            input_schema={
                "selected_api": _API,
                "connection_id": {**_CONNECTION, "required": True},
            },
        ),
        client_op(
            "get_zapier_settings_link",
            "get_settings_link",
            description="Get the page where the user manages this Zapier connection.",
            tags=(CONNECTIONS,),
            input_schema={},
        ),
    ]


def _skills() -> List[Operation]:
    content = _p(
        "string",
        "Markdown: the steps, the actions and fixed values.",
        "# Daily standup\n1. Find ...",
        True,
    )
    about = _p("string", "What it does, in one sentence.", "Posts the standup", True)
    return [
        client_op(
            "list_zapier_skills",
            "list_skills",
            description="List the saved Zapier skills: written recipes for a job.",
            tags=(SKILLS,),
            input_schema={},
        ),
        client_op(
            "get_zapier_skill",
            "get_skill",
            description="Read a skill before you follow it.",
            tags=(SKILLS, MAIN),
            input_schema={"name": _SKILL},
        ),
        client_op(
            "create_zapier_skill",
            "create_skill",
            description="Save a recipe as a skill.",
            tags=(SKILLS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Short name.", "daily standup", True),
                "description": about,
                "content": content,
            },
        ),
        client_op(
            "update_zapier_skill",
            "update_skill",
            description="Change a skill.",
            tags=(SKILLS,),
            parallelizable=False,
            input_schema={
                "name": _SKILL,
                "description": {**about, "required": False},
                "content": {**content, "required": False},
                "new_name": _p("string", "New name.", "standup"),
            },
        ),
        client_op(
            "delete_zapier_skill",
            "delete_skill",
            description="Delete a skill for good.",
            tags=(SKILLS,),
            parallelizable=False,
            destructive=True,
            input_schema={"name": _SKILL},
        ),
    ]


def _zaps() -> List[Operation]:
    about = _p("string", "What it does.", "Tells sales about new leads")
    return [
        client_op(
            "list_zapier_zaps",
            "list_zaps",
            description="List the user's Zaps: automations that run on their own.",
            tags=(ZAPS, MAIN),
            input_schema={
                "limit": _p("integer", "Results to return (max 100).", 50),
                "page": _PAGE,
            },
        ),
        client_op(
            "get_zapier_zap",
            "get_zap",
            description="Get a Zap with its version and trigger.",
            tags=(ZAPS,),
            input_schema={"zap_id": _ZAP},
        ),
        client_op(
            "create_zapier_zap",
            "create_zap",
            description="Create an empty Zap. Then make a draft, fill, test, publish.",
            tags=(ZAPS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "New leads to Slack", True),
                "description": about,
            },
        ),
        client_op(
            "import_classic_zapier_zap",
            "import_classic_zap",
            description=(
                "Copy a Classic Zap into a new Zap that can be changed. The old one "
                "keeps running."
            ),
            tags=(ZAPS,),
            parallelizable=False,
            input_schema={
                "classic_zap_id": _p(
                    "string", "Number from its address.", "213456789", True
                )
            },
        ),
        client_op(
            "update_zapier_zap",
            "update_zap",
            description="Rename or describe a Zap.",
            tags=(ZAPS,),
            parallelizable=False,
            input_schema={
                "zap_id": _ZAP,
                "name": _p("string", "New name.", "Leads to Slack"),
                "description": about,
            },
        ),
        client_op(
            "delete_zapier_zap",
            "delete_zap",
            description="Delete a Zap.",
            tags=(ZAPS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"zap_id": _ZAP},
        ),
        client_op(
            "set_zapier_zap_on",
            "set_zap_on",
            description="Turn a Zap on or off.",
            tags=(ZAPS, MAIN),
            parallelizable=False,
            input_schema={
                "zap_id": _ZAP,
                "on": _p("boolean", "false turns it off.", True),
            },
        ),
        client_op(
            "run_zapier_zap",
            "run_zap",
            description="Run a published Zap now. The answer has a trigger id.",
            tags=(ZAPS, MAIN),
            parallelizable=False,
            input_schema={"zap_id": _ZAP, "inputs": _INPUTS},
        ),
        client_op(
            "list_zapier_zap_versions",
            "list_versions",
            description="List the published versions of a Zap.",
            tags=(ZAPS,),
            input_schema={"zap_id": _ZAP},
        ),
        client_op(
            "get_zapier_zap_version",
            "get_version",
            description="Read one published version of a Zap.",
            tags=(ZAPS,),
            input_schema={
                "zap_id": _ZAP,
                "version_id": _p("string", "Version id.", "ver_01HZX3", True),
            },
        ),
    ]


def _drafts() -> List[Operation]:
    one = {"zap_id": _ZAP, "draft_id": _DRAFT}
    return [
        client_op(
            "create_zapier_draft",
            "create_draft",
            description="Start a draft from the live version of a Zap, or an empty one.",
            tags=(DRAFTS,),
            parallelizable=False,
            input_schema={"zap_id": _ZAP},
        ),
        client_op(
            "list_zapier_drafts",
            "list_drafts",
            description="List the open drafts of a Zap.",
            tags=(DRAFTS,),
            input_schema={"zap_id": _ZAP},
        ),
        client_op(
            "get_zapier_draft",
            "get_draft",
            description="Read a draft with its source files.",
            tags=(DRAFTS,),
            input_schema=dict(one),
        ),
        client_op(
            "save_zapier_draft",
            "save_draft",
            description=(
                "Save source, connections and trigger to a draft. Read the skill "
                "zapier:build-workflows first; list_zapier_tools shows the names that "
                "changes may have (tool update_workflow_draft)."
            ),
            tags=(DRAFTS,),
            parallelizable=False,
            input_schema={
                **one,
                "changes": _p(
                    "object",
                    "What to save, in Zapier's own names.",
                    {"source_files": {"index.ts": "export default ..."}},
                    True,
                ),
            },
        ),
        client_op(
            "test_zapier_draft",
            "test_draft",
            description=(
                "Run a draft once without publishing it. It uses the real apps: say so "
                "first when it sends or changes something."
            ),
            tags=(DRAFTS,),
            parallelizable=False,
            input_schema={**one, "inputs": _INPUTS},
        ),
        client_op(
            "publish_zapier_draft",
            "publish_draft",
            description="Make a draft the live version of its Zap.",
            tags=(DRAFTS,),
            parallelizable=False,
            input_schema=dict(one),
        ),
        client_op(
            "discard_zapier_draft",
            "discard_draft",
            description="Throw a draft away. The live version stays.",
            tags=(DRAFTS,),
            parallelizable=False,
            destructive=True,
            input_schema=dict(one),
        ),
    ]


def _runs() -> List[Operation]:
    return [
        client_op(
            "list_zapier_runs",
            "list_runs",
            description="List the runs of a Zap, live ones and tests.",
            tags=(RUNS, MAIN),
            input_schema={
                "zap_id": _ZAP,
                "kind": _p("string", "Only live or draft runs.", "live"),
                "limit": _p("integer", "Results to return (max 100).", 20),
                "page": _PAGE,
            },
        ),
        client_op(
            "get_zapier_run",
            "get_run",
            description="See how a run went, its output and why it failed.",
            tags=(RUNS, MAIN),
            input_schema={
                "run_id": _p("string", "Run id.", "run_01HZX3", True),
                "zap_id": {**_ZAP, "required": False},
            },
        ),
        client_op(
            "get_started_zapier_run",
            "get_started_run",
            description="Find the run that run_zapier_zap started.",
            tags=(RUNS,),
            input_schema={
                "trigger_id": _p("string", "Trigger id from it.", "trg_01HZX3", True)
            },
        ),
    ]


def _triggers() -> List[Operation]:
    trigger = _p("string", "Trigger key from the search.", "new_row", True)
    params = _p("object", "Values known already.", {"spreadsheet": "1AbC"})
    return [
        client_op(
            "find_zapier_triggers",
            "find_triggers",
            description="List what can start a Zap in an app.",
            tags=(TRIGGERS,),
            input_schema={"app": _p("string", "App name.", "google sheets", True)},
        ),
        client_op(
            "get_zapier_trigger_fields",
            "get_trigger_fields",
            description="Get the settings of a trigger.",
            tags=(TRIGGERS,),
            input_schema={
                "app": _p("string", "App name.", "google sheets", True),
                "trigger": trigger,
                "connection_id": _CONNECTION,
                "params": params,
            },
        ),
        client_op(
            "get_zapier_trigger_choices",
            "get_trigger_choices",
            description="List the values that a setting of a trigger may have.",
            tags=(TRIGGERS,),
            input_schema={
                "app": _p("string", "App name.", "google sheets", True),
                "trigger": trigger,
                "field": _p("string", "The setting.", "worksheet", True),
                "connection_id": _CONNECTION,
                "params": params,
                "search": _p("string", "Part of the name.", "leads"),
            },
        ),
    ]


def _server() -> List[Operation]:
    return [
        client_op(
            "get_zapier_account",
            "get_account",
            description="Who is connected, the mode, and whether Zaps can be built.",
            tags=(SERVER, MAIN),
            input_schema={},
        ),
        client_op(
            "list_zapier_tools",
            "list_tools",
            description=(
                "List the server's own tools with their inputs. In managed mode these "
                "are the actions the user picked."
            ),
            tags=(SERVER,),
            input_schema={"search": _p("string", "Words to look for.", "slack")},
        ),
        client_op(
            "call_zapier_tool",
            "call_tool",
            description=(
                "Use one of the listed tools directly. It may change something: ask "
                "first."
            ),
            tags=(SERVER,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "name": _p("string", "Tool name.", "slack_send_message", True),
                "inputs": _p("object", "Its inputs.", {"instructions": "Say hi"}),
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_actions(),
        *_connections(),
        *_skills(),
        *_zaps(),
        *_drafts(),
        *_runs(),
        *_triggers(),
        *_server(),
    ]
