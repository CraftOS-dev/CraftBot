"""Asana operations: schemas over AsanaClient.

No operation declares an ``account`` input: the host injects it. Every one
that needs a workspace takes an optional ``workspace``.

Left out on purpose:

- Adding and removing people of a workspace or team, creating teams, roles,
  access requests, the audit log and organization exports: administration a
  person does.
- Webhooks and event streams: they need a public address or constant polling.
- Creating custom fields, custom types and templates, and rules: set up once,
  on screen.
- Allocations, budgets, rates, timesheet approvals, out-of-office entries, AI
  Studio, tables and Command: products for a few plans with their own workflow.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_W = {"workspace": _p("string", "Workspace name, when not the usual one.", "Acme")}
_TASK = _p("string", "Task id, custom id (ENG-12) or link.", "1208123456789012", True)
_PROJECT = _p("string", "Project name, link or id.", "Website relaunch", True)
_SECTION = _p("string", "Section name or id.", "In progress", True)
_PORTFOLIO = _p("string", "Portfolio name, link or id.", "2027 launches", True)
_GOAL = _p("string", "Goal name, link or id.", "Double the readers", True)
_TAG = _p("string", "Tag name or id.", "urgent", True)
_LIMIT = _p("integer", "Results to return (max 100).", 50)
_PAGE = _p("string", "next from the previous page.", "")
_MARKDOWN = "Markdown."
_NONE = '"none" clears it.'
_COLOR = _p(
    "string",
    "dark- or light- with pink, green, blue, red, teal, brown, orange, purple or "
    "warm-gray.",
    "light-blue",
)
_SUBJECT = {
    "project": _p("string", "Project name, link or id.", "Website relaunch"),
    "portfolio": _p("string", "Or a portfolio.", "2027 launches"),
    "goal": _p("string", "Or a goal.", "Double the readers"),
}
_TASK_FIELDS = {
    "description": _p("string", _MARKDOWN, "Write 800 words about the launch."),
    "assignee": _p("string", f"Name, email or me. {_NONE}", "me"),
    "due": _p("string", f"Date, or date and time. {_NONE}", "2027-01-15"),
    "start": _p("string", f"Date, or date and time. {_NONE}", "2027-01-08"),
    "parent": _p(
        "string", f"Parent task: makes it a subtask. {_NONE}", "1208123456780000"
    ),
    "fields": _p(
        "object", "Custom fields by name.", {"Priority": "High", "Budget": 500}
    ),
}

TASKS = "asana_tasks"
COMMENTS = "asana_comments"
FILES = "asana_files"
PROJECTS = "asana_projects"
SECTIONS = "asana_sections"
STATUS = "asana_status"
PORTFOLIOS = "asana_portfolios"
GOALS = "asana_goals"
TIME = "asana_time"
TAGS = "asana_tags"
WORKSPACE = "asana_workspace"
MAIN = "asana"


def _tasks() -> List[Operation]:
    return [
        client_op(
            "list_asana_tasks",
            "list_tasks",
            description=(
                "List tasks of a person, project, section or tag: the user's own when "
                "nothing is given. Shows open ones only unless include_completed is "
                "true."
            ),
            tags=(TASKS, MAIN),
            input_schema={
                "assignee": _p("string", "Name, email or me.", "me"),
                "project": _p(
                    "string", "Project name, link or id.", "Website relaunch"
                ),
                "section": _p("string", "Section of the project.", "In progress"),
                "tag": _p("string", "Tag name, alone.", "urgent"),
                "include_completed": _p("boolean", "Default false.", False),
                "updated_after": _p("string", "Date or time.", "2026-12-20"),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "search_asana_tasks",
            "search_tasks",
            description=(
                "Find tasks by words, people, projects, tags and dates together. Needs "
                "a paid Asana plan."
            ),
            tags=(TASKS, MAIN),
            input_schema={
                "text": _p(
                    "string", "Words in the name or description.", "landing page"
                ),
                "assignee": _p("string", "Name, email or me.", "me"),
                "projects": _p("array", "In any of these.", ["Website relaunch"]),
                "tags": _p("array", "With any of these.", ["urgent"]),
                "completed": _p("boolean", "Omit for both.", False),
                "created_by": _p("string", "Name, email or me.", "ada@acme.com"),
                "due_before": _p("string", "Date, included.", "2027-01-15"),
                "due_after": _p("string", "Date, included.", "2027-01-01"),
                "updated_after": _p("string", "Date or UTC time.", "2026-12-20"),
                "blocked": _p("boolean", "Waits on another task.", True),
                "sort_by": _p(
                    "string",
                    "modified_at (default), due_date, created_at, completed_at, likes "
                    "or relevance.",
                    "due_date",
                ),
                "limit": _LIMIT,
                **_W,
            },
        ),
        client_op(
            "get_asana_task",
            "get_task",
            description=(
                "Get a task with its description, comments, subtasks, dependencies, "
                "custom fields and files."
            ),
            tags=(TASKS, MAIN),
            input_schema={"task": _TASK, **_W},
        ),
        client_op(
            "create_asana_task",
            "create_task",
            description=(
                "Create a task in a project, or in the user's own list without one."
            ),
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Write the launch post", True),
                "project": _p(
                    "string", "Project name, link or id.", "Website relaunch"
                ),
                "section": _p("string", "Section of the project.", "To do"),
                **_TASK_FIELDS,
                "followers": _p("array", "Names or emails.", ["ada@acme.com"]),
                "tags": _p("array", "Tag names.", ["urgent"]),
                "kind": _p("string", "task (default), milestone or approval.", "task"),
                **_W,
            },
        ),
        client_op(
            "update_asana_task",
            "update_task",
            description=(
                "Change a task: complete it, name, text, person, dates, parent or "
                "custom fields."
            ),
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "name": _p("string", "New name.", "Write and send the post"),
                "completed": _p("boolean", "true completes, false reopens.", True),
                **_TASK_FIELDS,
                "approval": _p(
                    "string",
                    "For approvals: approved, rejected, changes_requested or pending.",
                    "approved",
                ),
                **_W,
            },
        ),
        client_op(
            "delete_asana_task",
            "delete_task",
            description="Move a task to the trash. Asana deletes it after 30 days.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"task": _TASK, **_W},
        ),
        client_op(
            "duplicate_asana_task",
            "duplicate_task",
            description="Copy a task.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "name": _p("string", "Name of the copy.", "Write the February post"),
                "include": _p(
                    "array",
                    "What to copy: notes, assignee, subtasks, attachments, tags, "
                    "followers, projects, dates, dependencies, parent.",
                    ["notes", "subtasks", "projects"],
                ),
                **_W,
            },
        ),
        client_op(
            "set_asana_task_project",
            "set_task_project",
            description=(
                "Move a task to a section, add it to one more project, or take it out "
                "of one."
            ),
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "project": _PROJECT,
                "section": _p("string", "Section to put it in.", "In progress"),
                "included": _p("boolean", "false takes it out.", True),
                **_W,
            },
        ),
        client_op(
            "set_asana_task_dependency",
            "set_task_dependency",
            description="Make a task wait on other tasks, or no longer.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "waits_on": _p(
                    "array", "Tasks to wait on.", ["1208123456780001"], True
                ),
                "related": _p("boolean", "false removes it.", True),
                **_W,
            },
        ),
        client_op(
            "set_asana_task_tag",
            "set_task_tag",
            description="Put a tag on a task, or take it off.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "tag": _TAG,
                "tagged": _p("boolean", "false takes it off.", True),
                **_W,
            },
        ),
        client_op(
            "set_asana_task_followers",
            "set_task_followers",
            description="Add collaborators to a task, or remove them.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "people": _p("array", "Names or emails.", ["ada@acme.com"], True),
                "following": _p("boolean", "false removes them.", True),
                **_W,
            },
        ),
    ]


def _comments() -> List[Operation]:
    comment = _p("string", "Comment id.", "1208123456789111", True)
    return [
        client_op(
            "list_asana_comments",
            "list_comments",
            description="Read the comments of a task, newest first.",
            tags=(COMMENTS,),
            input_schema={
                "task": _TASK,
                "include_changes": _p("boolean", "Also what changed on it.", False),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "add_asana_comment",
            "add_comment",
            description="Comment on a task. Its collaborators are notified.",
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "text": _p("string", _MARKDOWN, "The draft is ready.", True),
                "mention": _p("array", "People to @mention first.", ["ada@acme.com"]),
                "reply_to": _p("string", "Id of the comment to answer.", ""),
                "pinned": _p("boolean", "Pin it. Default false.", False),
                **_W,
            },
        ),
        client_op(
            "update_asana_comment",
            "update_comment",
            description="Change or pin a comment of the user.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                "comment_id": comment,
                "text": _p("string", _MARKDOWN, "The final draft is ready."),
                "pinned": _p("boolean", "Pin or unpin.", True),
            },
        ),
        client_op(
            "delete_asana_comment",
            "delete_comment",
            description="Delete a comment of the user.",
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"comment_id": comment},
        ),
    ]


def _files() -> List[Operation]:
    file_id = _p("string", "File id from get_asana_task.", "1208123456789222", True)
    return [
        client_op(
            "upload_file_to_asana",
            "upload_file",
            description="Upload a local file to a task or project.",
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "Path.", "C:/Users/me/Documents/brief.pdf", True),
                "task": _p("string", "Task id or link.", "1208123456789012"),
                "project": _p("string", "Or a project.", "Website relaunch"),
                "name": _p("string", "Name to show.", "Brief.pdf"),
                **_W,
            },
        ),
        client_op(
            "attach_link_to_asana_task",
            "attach_link",
            description="Attach a web address to a task.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "url": _p("string", "Address.", "https://acme.com/brief", True),
                "name": _p("string", "Name to show.", "Brief"),
                **_W,
            },
        ),
        client_op(
            "download_asana_file",
            "download_file",
            description="Save a file from Asana to a local folder.",
            tags=(FILES,),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "file_id": file_id,
                "folder": _p("string", "Folder.", "C:/Users/me/Downloads", True),
                "name": _p("string", "File name to use.", "brief.pdf"),
            },
        ),
        client_op(
            "delete_asana_file",
            "delete_file",
            description="Delete a file or link from its task.",
            tags=(FILES,),
            parallelizable=False,
            destructive=True,
            input_schema={"file_id": file_id},
        ),
    ]


_PROJECT_FIELDS = {
    "description": _p("string", _MARKDOWN, "The new site and shop."),
    "owner": _p("string", f"Name, email or me. {_NONE}", "me"),
    "start": _p("string", f"Date. {_NONE}", "2027-01-04"),
    "due": _p("string", f"Date. {_NONE}", "2027-03-31"),
    "color": _COLOR,
    "privacy": _p("string", "public_to_workspace or private.", "private"),
}


def _projects() -> List[Operation]:
    return [
        client_op(
            "list_asana_projects",
            "list_projects",
            description="List projects, or find them by name.",
            tags=(PROJECTS, MAIN),
            input_schema={
                "search": _p("string", "Part of the name.", "website"),
                "team": _p("string", "Only this team.", "Marketing"),
                "archived": _p("boolean", "Default false.", False),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "get_asana_project",
            "get_project",
            description=(
                "Get a project with its sections, members, custom fields and number of "
                "open and done tasks."
            ),
            tags=(PROJECTS, MAIN),
            input_schema={"project": _PROJECT, **_W},
        ),
        client_op(
            "create_asana_project",
            "create_project",
            description="Create a project with its sections.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Website relaunch", True),
                "team": _p("string", "Team it belongs to.", "Marketing"),
                "sections": _p(
                    "array", "Sections in order.", ["To do", "Doing", "Done"]
                ),
                "view": _p(
                    "string", "list (default), board, calendar, timeline.", "board"
                ),
                **_PROJECT_FIELDS,
                **_W,
            },
        ),
        client_op(
            "update_asana_project",
            "update_project",
            description="Change or archive a project.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "New name.", "Website 2027"),
                **_PROJECT_FIELDS,
                "archived": _p("boolean", "true archives, false brings back.", False),
                **_W,
            },
        ),
        client_op(
            "delete_asana_project",
            "delete_project",
            description=(
                "Delete a project. Tasks that are only in this project go with it."
            ),
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, **_W},
        ),
        client_op(
            "duplicate_asana_project",
            "duplicate_project",
            description="Copy a project with its tasks.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "Name of the copy.", "Website relaunch 2", True),
                "include": _p(
                    "array",
                    "What to copy: allocations, forms, members, notes, task_assignee, "
                    "task_attachments, task_dates, task_dependencies, task_followers, "
                    "task_notes, task_projects, task_subtasks, task_tags.",
                    ["notes", "task_notes", "task_subtasks"],
                ),
                **_W,
            },
        ),
        client_op(
            "set_asana_project_members",
            "set_project_members",
            description="Add people to a project, or remove them.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "people": _p("array", "Names or emails.", ["ada@acme.com"], True),
                "included": _p("boolean", "false removes them.", True),
                **_W,
            },
        ),
        client_op(
            "list_asana_templates",
            "list_templates",
            description="List project templates, or the task templates of a project.",
            tags=(PROJECTS,),
            input_schema={
                "kind": _p("string", "project (default) or task.", "project"),
                "project": _p("string", "Project, for kind task.", "Website relaunch"),
                **_W,
            },
        ),
        client_op(
            "create_asana_item_from_template",
            "create_from_template",
            description="Create a project or task from a template.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "template_id": _p(
                    "string", "Id from list_asana_templates.", "1208123456789333", True
                ),
                "name": _p("string", "Name.", "Onboard Ada", True),
                "kind": _p("string", "project (default) or task.", "project"),
                "team": _p("string", "Team of the new project.", "Marketing"),
                **_W,
            },
        ),
    ]


def _sections() -> List[Operation]:
    before = _p("string", "Put it in front of this section.", "Done")
    return [
        client_op(
            "create_asana_section",
            "create_section",
            description="Add a section or board column to a project.",
            tags=(SECTIONS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "Name.", "Review", True),
                "before": before,
                **_W,
            },
        ),
        client_op(
            "update_asana_section",
            "update_section",
            description="Rename or move a section.",
            tags=(SECTIONS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "section": _SECTION,
                "name": _p("string", "New name.", "In review"),
                "before": before,
                **_W,
            },
        ),
        client_op(
            "delete_asana_section",
            "delete_section",
            description="Delete an empty section.",
            tags=(SECTIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, "section": _SECTION, **_W},
        ),
    ]


def _status() -> List[Operation]:
    return [
        client_op(
            "list_asana_status_updates",
            "list_status_updates",
            description="Read the status updates of a project, portfolio or goal.",
            tags=(STATUS,),
            input_schema={**_SUBJECT, "limit": _LIMIT, "page": _PAGE, **_W},
        ),
        client_op(
            "post_asana_status_update",
            "post_status_update",
            description=(
                "Post a status update on a project, portfolio or goal. Its members "
                "receive it."
            ),
            tags=(STATUS, MAIN),
            parallelizable=False,
            input_schema={
                "title": _p("string", "Title.", "Week 2", True),
                "text": _p("string", _MARKDOWN, "The shop is ready for testing.", True),
                "status": _p(
                    "string",
                    "on_track, at_risk, off_track, on_hold or complete; for goals also "
                    "achieved, partial, missed or dropped.",
                    "on_track",
                    True,
                ),
                **_SUBJECT,
                **_W,
            },
        ),
        client_op(
            "delete_asana_status_update",
            "delete_status_update",
            description="Delete a status update.",
            tags=(STATUS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "update_id": _p("string", "Update id.", "1208123456789444", True)
            },
        ),
    ]


def _portfolios() -> List[Operation]:
    return [
        client_op(
            "list_asana_portfolios",
            "list_portfolios",
            description="List the portfolios the user owns.",
            tags=(PORTFOLIOS,),
            input_schema={"limit": _LIMIT, "page": _PAGE, **_W},
        ),
        client_op(
            "get_asana_portfolio",
            "get_portfolio",
            description="Get a portfolio with its projects, their status and dates.",
            tags=(PORTFOLIOS,),
            input_schema={
                "portfolio": _PORTFOLIO,
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "create_asana_portfolio",
            "create_portfolio",
            description="Create a portfolio of projects.",
            tags=(PORTFOLIOS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "2027 launches", True),
                "projects": _p("array", "Projects to add.", ["Website relaunch"]),
                "color": _COLOR,
                "public": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "update_asana_portfolio",
            "update_portfolio",
            description="Change a portfolio's name, color or dates.",
            tags=(PORTFOLIOS,),
            parallelizable=False,
            input_schema={
                "portfolio": _PORTFOLIO,
                "name": _p("string", "New name.", "Launches"),
                "color": _COLOR,
                "start": _p("string", "Date.", "2027-01-01"),
                "due": _p("string", "Date.", "2027-12-31"),
                **_W,
            },
        ),
        client_op(
            "delete_asana_portfolio",
            "delete_portfolio",
            description="Delete a portfolio. Its projects stay.",
            tags=(PORTFOLIOS,),
            parallelizable=False,
            destructive=True,
            input_schema={"portfolio": _PORTFOLIO, **_W},
        ),
        client_op(
            "set_asana_portfolio_project",
            "set_portfolio_project",
            description="Put a project into a portfolio, or take it out.",
            tags=(PORTFOLIOS,),
            parallelizable=False,
            input_schema={
                "portfolio": _PORTFOLIO,
                "project": _PROJECT,
                "included": _p("boolean", "false takes it out.", True),
                **_W,
            },
        ),
    ]


def _goals() -> List[Operation]:
    return [
        client_op(
            "list_asana_goals",
            "list_goals",
            description="List goals with their progress.",
            tags=(GOALS,),
            input_schema={
                "team": _p("string", "Only this team.", "Marketing"),
                "company_only": _p("boolean", "Only company goals.", False),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "get_asana_goal",
            "get_goal",
            description="Get a goal with what supports it.",
            tags=(GOALS,),
            input_schema={"goal": _GOAL, **_W},
        ),
        client_op(
            "create_asana_goal",
            "create_goal",
            description=(
                "Create a goal, measured when target is given. It is a company goal "
                "unless team is given."
            ),
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Double the readers", True),
                "period": _p(
                    "string",
                    "Time period as Asana names it. Default: the current one.",
                    "Q1 FY27",
                ),
                "due": _p("string", "Date.", "2027-03-31"),
                "description": _p("string", _MARKDOWN, "From 5,000 to 10,000."),
                "team": _p("string", "Team it belongs to.", "Marketing"),
                "owner": _p("string", "Name, email or me (default).", "me"),
                "target": _p("number", "Value to reach.", 10000),
                "start_value": _p("number", "Value now.", 5000),
                "unit": _p("string", "none (default) or percentage.", "none"),
                **_W,
            },
        ),
        client_op(
            "update_asana_goal",
            "update_goal",
            description="Record progress on a goal, or change it.",
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "goal": _GOAL,
                "progress": _p("number", "Current value of the measure.", 6200),
                "status": _p(
                    "string",
                    "green, yellow, red, missed, achieved, partial or dropped.",
                    "green",
                ),
                "name": _p("string", "New name.", "Double the newsletter"),
                "due": _p("string", "Date.", "2027-04-30"),
                "owner": _p("string", "Name, email or me.", "ada@acme.com"),
                "description": _p("string", _MARKDOWN, "From 5,000 to 10,000."),
                **_W,
            },
        ),
        client_op(
            "delete_asana_goal",
            "delete_goal",
            description="Delete a goal.",
            tags=(GOALS,),
            parallelizable=False,
            destructive=True,
            input_schema={"goal": _GOAL, **_W},
        ),
    ]


def _time() -> List[Operation]:
    entry = _p("string", "Time entry id.", "1208123456789555", True)
    return [
        client_op(
            "list_asana_time",
            "list_time",
            description=(
                "List tracked time with the total, by task, project, person and dates: "
                "the user's own when nothing is given."
            ),
            tags=(TIME,),
            input_schema={
                "task": _p("string", "Task id or link.", "1208123456789012"),
                "project": _p("string", "Project name.", "Website relaunch"),
                "person": _p("string", "Name, email or me.", "me"),
                "start": _p("string", "First day.", "2026-12-01"),
                "end": _p("string", "Last day.", "2026-12-31"),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "add_asana_time",
            "add_time",
            description="Record time worked on a task.",
            tags=(TIME,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "minutes": _p("integer", "How long.", 90, True),
                "day": _p("string", "Date. Default: today.", "2026-12-29"),
                "description": _p("string", "What was done.", "Draft"),
                "billable": _p("boolean", "Billable or not.", True),
                **_W,
            },
        ),
        client_op(
            "update_asana_time",
            "update_time",
            description="Change a time entry.",
            tags=(TIME,),
            parallelizable=False,
            input_schema={
                "entry_id": entry,
                "minutes": _p("integer", "How long.", 60),
                "day": _p("string", "Date.", "2026-12-28"),
                "description": _p("string", "What was done.", "Draft and images"),
            },
        ),
        client_op(
            "delete_asana_time",
            "delete_time",
            description="Delete a time entry.",
            tags=(TIME,),
            parallelizable=False,
            destructive=True,
            input_schema={"entry_id": entry},
        ),
    ]


def _tags() -> List[Operation]:
    return [
        client_op(
            "list_asana_tags",
            "list_tags",
            description="List tags, or find them by name.",
            tags=(TAGS,),
            input_schema={
                "search": _p("string", "Part of the name.", "urg"),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "create_asana_tag",
            "create_tag",
            description="Create a tag.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "urgent", True),
                "color": _COLOR,
                "notes": _p("string", "What it means.", "Needs an answer today"),
                **_W,
            },
        ),
        client_op(
            "update_asana_tag",
            "update_tag",
            description="Rename or recolor a tag.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={
                "tag": _TAG,
                "name": _p("string", "New name.", "today"),
                "color": _COLOR,
                **_W,
            },
        ),
        client_op(
            "delete_asana_tag",
            "delete_tag",
            description="Delete a tag and take it off every task.",
            tags=(TAGS,),
            parallelizable=False,
            destructive=True,
            input_schema={"tag": _TAG, **_W},
        ),
    ]


def _workspace() -> List[Operation]:
    return [
        client_op(
            "get_asana_account",
            "get_account",
            description="Who is connected, and the workspaces they can use.",
            tags=(WORKSPACE,),
            input_schema={},
        ),
        client_op(
            "list_asana_teams",
            "list_teams",
            description="List the teams of the workspace.",
            tags=(WORKSPACE, MAIN),
            input_schema={"limit": _LIMIT, "page": _PAGE, **_W},
        ),
        client_op(
            "list_asana_people",
            "list_people",
            description="List or find people of the workspace or a team.",
            tags=(WORKSPACE, MAIN),
            input_schema={
                "search": _p("string", "Part of a name or email.", "ada"),
                "team": _p("string", "Only this team.", "Marketing"),
                **_W,
            },
        ),
        client_op(
            "list_asana_notifications",
            "list_notifications",
            description="Read the user's Asana inbox.",
            tags=(WORKSPACE, MAIN),
            input_schema={
                "unread_only": _p("boolean", "Default true.", True),
                "limit": _LIMIT,
                "page": _PAGE,
                **_W,
            },
        ),
        client_op(
            "mark_asana_notifications",
            "mark_notifications",
            description="Mark inbox notifications as read or unread.",
            tags=(WORKSPACE,),
            parallelizable=False,
            input_schema={
                "notification_ids": _p(
                    "array", "Ids from the inbox.", ["1208123456789666"], True
                ),
                "read": _p("boolean", "false marks them unread.", True),
                **_W,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_tasks(),
        *_comments(),
        *_files(),
        *_projects(),
        *_sections(),
        *_status(),
        *_portfolios(),
        *_goals(),
        *_time(),
        *_tags(),
        *_workspace(),
    ]
