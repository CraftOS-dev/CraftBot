"""ClickUp operations: schemas over ClickUpClient.

No operation declares an ``account`` input: the host injects it. Every one
that needs a Workspace takes an optional ``workspace``.

Left out on purpose:

- Inviting, editing and removing people, guests and groups, roles, seats,
  plan, permissions and the audit log: administration a person does.
- Webhooks: they need a public address.
- Creating and changing views, custom fields and templates, and choosing the
  ClickApps of a Space: set up once, on screen.
- AI skills and credits, people fields, personal priorities, scheduled
  messages, time estimates per person and followers: rarely asked for.
- Time entry tags and history: the entry itself can be changed.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_W = {"workspace": _p("string", "Workspace name, when not the usual one.", "Acme")}
_TASK = _p("string", "Task id, custom id or link.", "86b4x2k9m", True)
_LIST = _p(
    "string",
    'List name, link or id. "Marketing / Blog" tells equal names apart.',
    "Blog",
    True,
)
_SPACE = _p("string", "Space name or id.", "Marketing", True)
_COMMENT = _p("string", "Comment id.", "90110200841741", True)
_DOC = _p("string", "Doc id or link.", "2ky4b-1234", True)
_PAGE_ID = _p("string", "page_id from get_clickup_doc.", "2ky4b-5678", True)
_GOAL = _p("string", "Goal id.", "e53a033c-900e-462d-a849-4a216b06d930", True)
_TARGET = _p("string", "Target id.", "947d46ed-1c6c-4a64-9f53-3a5e6f7a8b9c", True)
_MESSAGE = _p("string", "Message id.", "80110001234567", True)
_ENTRY = _p("string", "Time entry id.", "4207094451598598611", True)
_LIMIT = _p("integer", "Results to return (max 100).", 30)
_NEXT = _p("string", "next from the previous page.", "")
_MARKDOWN = "Markdown."
_NONE = '"none" clears it.'
_PLACES = {
    "list": _p("string", "List name, link or id.", "Blog"),
    "folder": _p("string", "Folder name, link or id.", "Campaigns"),
    "space": _p("string", "Space name or id.", "Marketing"),
}
_TASK_FIELDS = {
    "description": _p("string", _MARKDOWN, "Write 800 words about the launch."),
    "status": _p("string", "Status of the List.", "in progress"),
    "priority": _p("string", "urgent, high, normal, low or none.", "high"),
    "due_date": _p("string", f"Date, or date and time. {_NONE}", "2027-01-15"),
    "start_date": _p("string", f"Date, or date and time. {_NONE}", "2027-01-08"),
    "parent": _p("string", "Parent task: makes it a subtask.", "86b4x2k00"),
    "estimate_minutes": _p("integer", "Time estimate.", 90),
    "points": _p("number", "Sprint points.", 3),
}

TASKS = "clickup_tasks"
COMMENTS = "clickup_comments"
CHECKLISTS = "clickup_checklists"
STRUCTURE = "clickup_structure"
TAGS = "clickup_tags"
TIME = "clickup_time"
GOALS = "clickup_goals"
DOCS = "clickup_docs"
CHAT = "clickup_chat"
WORKSPACE = "clickup_workspace"
MAIN = "clickup"


def _tasks() -> List[Operation]:
    return [
        client_op(
            "list_clickup_tasks",
            "list_tasks",
            description=(
                "List or find tasks by person, List, Folder, Space, status, tag, words "
                "in the name or date, last changed first. Shows open ones only unless "
                "include_closed is true."
            ),
            tags=(TASKS, MAIN),
            input_schema={
                "assignee": _p("string", "Name, email or me.", "me"),
                **_PLACES,
                "statuses": _p("array", "Status names.", ["in progress"]),
                "tags": _p("array", "Tag names.", ["launch"]),
                "words": _p("string", "Words in the task name.", "landing page"),
                "due_before": _p("string", "Date, included.", "2027-01-15"),
                "due_after": _p("string", "Date.", "2027-01-01"),
                "updated_after": _p("string", "Date or time.", "2026-12-20"),
                "include_closed": _p("boolean", "Default false.", False),
                "subtasks": _p("boolean", "Default true.", True),
                "order_by": _p(
                    "string", "updated (default), created or due_date.", "updated"
                ),
                "limit": _LIMIT,
                "page": _p("integer", "next_page from the previous answer.", 0),
                **_W,
            },
        ),
        client_op(
            "get_clickup_task",
            "get_task",
            description=(
                "Get a task with its description, subtasks, checklists, custom fields, "
                "relations and files."
            ),
            tags=(TASKS, MAIN),
            input_schema={"task": _TASK, **_W},
        ),
        client_op(
            "create_clickup_task",
            "create_task",
            description="Create a task in a List, or a subtask with parent.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Write the launch post", True),
                "list": _LIST,
                **_TASK_FIELDS,
                "assignees": _p("array", "Names, emails or me.", ["me"]),
                "tags": _p("array", "Tag names.", ["launch"]),
                "fields": _p(
                    "object", "Custom fields by name.", {"Channel": "Newsletter"}
                ),
                **_W,
            },
        ),
        client_op(
            "update_clickup_task",
            "update_task",
            description=(
                "Change a task: name, text, status, priority, dates, people, parent, "
                "estimate or archived."
            ),
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "name": _p("string", "New name.", "Write and send the post"),
                **_TASK_FIELDS,
                "add_assignees": _p("array", "Names, emails or me.", ["me"]),
                "remove_assignees": _p("array", "Names or emails.", ["ada@acme.com"]),
                "add_watchers": _p("array", "Names or emails.", ["ada@acme.com"]),
                "remove_watchers": _p("array", "Names or emails.", ["ada@acme.com"]),
                "archived": _p("boolean", "true archives, false brings back.", False),
                **_W,
            },
        ),
        client_op(
            "set_clickup_task_fields",
            "set_task_fields",
            description=(
                "Set custom fields of a task by name, with plain values: an option "
                "name, a list of labels, a number, a date, people. none empties one."
            ),
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "fields": _p(
                    "object",
                    "Field names and values.",
                    {"Channel": "Newsletter", "Budget": 500, "Go live": "2027-01-20"},
                    True,
                ),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_task",
            "delete_task",
            description="Move a task to the trash. ClickUp deletes it after 30 days.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"task": _TASK, **_W},
        ),
        client_op(
            "move_clickup_task",
            "move_task",
            description="Move a task to another List, with its custom fields.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={"task": _TASK, "list": _LIST, **_W},
        ),
        client_op(
            "set_clickup_task_in_list",
            "set_task_in_list",
            description="Also show a task in one more List, or no longer.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "list": _LIST,
                "included": _p("boolean", "false takes it out.", True),
                **_W,
            },
        ),
        client_op(
            "merge_clickup_tasks",
            "merge_tasks",
            description=(
                "Merge duplicate tasks into one. The merged tasks are gone afterwards."
            ),
            tags=(TASKS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "into": _p("string", "The task that stays.", "86b4x2k9m", True),
                "tasks": _p("array", "The tasks to merge.", ["86b4x2k01"], True),
                **_W,
            },
        ),
        client_op(
            "set_clickup_task_tag",
            "set_task_tag",
            description="Put a tag on a task, or take it off.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "tag": _p("string", "Tag name.", "launch", True),
                "tagged": _p("boolean", "false takes it off.", True),
                **_W,
            },
        ),
        client_op(
            "set_clickup_task_relation",
            "set_task_relation",
            description=(
                "Make a task wait on another, block it, or link to it. related false "
                "removes the relation."
            ),
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "other_task": _p("string", "The other task.", "86b4x2k01", True),
                "relation": _p(
                    "string",
                    "What task is to the other: waiting_on, blocking or linked "
                    "(default).",
                    "waiting_on",
                ),
                "related": _p("boolean", "false removes it.", True),
                **_W,
            },
        ),
        client_op(
            "get_clickup_time_in_status",
            "get_time_in_status",
            description="How long a task has been in each status.",
            tags=(TASKS,),
            input_schema={"task": _TASK, **_W},
        ),
        client_op(
            "attach_file_to_clickup_task",
            "attach_file",
            description="Upload a local file to a task.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "task": _TASK,
                "file": _p("string", "Path.", "C:/Users/me/Documents/brief.pdf", True),
                "name": _p("string", "Name to show.", "Brief.pdf"),
                **_W,
            },
        ),
        client_op(
            "create_clickup_task_from_template",
            "create_task_from_template",
            description="Create a task from a task template.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Onboard Ada", True),
                "list": _LIST,
                "template_id": _p(
                    "string", "Id from list_clickup_templates.", "t-86b4x2k", True
                ),
                **_W,
            },
        ),
        client_op(
            "list_clickup_views",
            "list_views",
            description="List the saved views of a List, Folder, Space or Workspace.",
            tags=(TASKS,),
            input_schema={**_PLACES, **_W},
        ),
        client_op(
            "get_clickup_view_tasks",
            "get_view_tasks",
            description="List the tasks that a saved view shows.",
            tags=(TASKS,),
            input_schema={
                "view_id": _p("string", "View id.", "3c-105", True),
                "page": _p("integer", "next_page from the previous answer.", 0),
            },
        ),
    ]


def _comments() -> List[Operation]:
    where = {
        "task": _p("string", "Task id or link.", "86b4x2k9m"),
        "list": _p("string", "Or a List.", "Blog"),
    }
    return [
        client_op(
            "list_clickup_comments",
            "list_comments",
            description="Read comments of a task or List, or the replies to a comment.",
            tags=(COMMENTS, MAIN),
            input_schema={
                **where,
                "comment_id": _p("string", "Show the replies to this comment.", ""),
                "before": _NEXT,
                **_W,
            },
        ),
        client_op(
            "add_clickup_comment",
            "add_comment",
            description="Comment on a task or List, or answer a comment.",
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "text": _p("string", _MARKDOWN, "The draft is ready.", True),
                **where,
                "reply_to": _p("string", "Id of the comment to answer.", ""),
                "assignee": _p("string", "Assign the comment to a person.", "Ada"),
                "notify_all": _p(
                    "boolean", "Also notify the user. Default false.", False
                ),
                **_W,
            },
        ),
        client_op(
            "update_clickup_comment",
            "update_comment",
            description="Change a comment, resolve it or assign it.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                "comment_id": _COMMENT,
                "text": _p("string", "New text.", "The final draft is ready."),
                "resolved": _p("boolean", "true resolves it.", True),
                "assignee": _p("string", "Name, email or me.", "Ada"),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_comment",
            "delete_comment",
            description="Delete a comment.",
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"comment_id": _COMMENT},
        ),
    ]


def _checklists() -> List[Operation]:
    checklist = _p(
        "string", "Checklist id.", "b955c4dc-b8a8-48d8-a0c6-b4200788a683", True
    )
    item = _p("string", "Item id.", "21e08dc8-e491-47f5-9fd8-d1dc4cedcc6f", True)
    return [
        client_op(
            "add_clickup_checklist",
            "add_checklist",
            description="Add a checklist with its items to a task.",
            tags=(CHECKLISTS,),
            parallelizable=False,
            input_schema={
                "task": _TASK,
                "name": _p("string", "Name.", "Before launch"),
                "items": _p("array", "Items in order.", ["Proofread", "Add images"]),
                **_W,
            },
        ),
        client_op(
            "add_clickup_checklist_items",
            "add_checklist_items",
            description="Add items to a checklist.",
            tags=(CHECKLISTS,),
            parallelizable=False,
            input_schema={
                "checklist_id": checklist,
                "items": _p("array", "Items in order.", ["Send to Ada"], True),
            },
        ),
        client_op(
            "update_clickup_checklist_item",
            "update_checklist_item",
            description="Check, uncheck, rename or assign a checklist item.",
            tags=(CHECKLISTS,),
            parallelizable=False,
            input_schema={
                "checklist_id": checklist,
                "item_id": item,
                "done": _p("boolean", "true checks it.", True),
                "name": _p("string", "New text.", "Proofread twice"),
                "assignee": _p("string", "Name, email or me.", "me"),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_checklist",
            "delete_checklist",
            description="Delete a checklist, or one item of it.",
            tags=(CHECKLISTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "checklist_id": checklist,
                "item_id": {**item, "required": False},
            },
        ),
    ]


def _structure() -> List[Operation]:
    kind = _p("string", "space, folder or list.", "list", True)
    place = _p("string", "Its name, link or id.", "Blog", True)
    return [
        client_op(
            "get_clickup_structure",
            "get_structure",
            description="Show all Spaces with their Folders and Lists.",
            tags=(STRUCTURE, MAIN),
            input_schema={"space": _PLACES["space"], **_W},
        ),
        client_op(
            "get_clickup_list",
            "get_list",
            description="Get a List with its statuses and custom fields.",
            tags=(STRUCTURE, MAIN),
            input_schema={"list": _LIST, **_W},
        ),
        client_op(
            "create_clickup_space",
            "create_space",
            description="Create a Space.",
            tags=(STRUCTURE,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Marketing", True),
                "private": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "create_clickup_folder",
            "create_folder",
            description="Create a Folder in a Space.",
            tags=(STRUCTURE,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Campaigns", True),
                "space": _SPACE,
                "parent_folder": _p("string", "Folder to put it in.", "2027"),
                **_W,
            },
        ),
        client_op(
            "create_clickup_list",
            "create_list",
            description="Create a List in a Space or Folder.",
            tags=(STRUCTURE, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Blog", True),
                "space": _PLACES["space"],
                "folder": _p("string", "Or the Folder.", "Campaigns"),
                "description": _p("string", _MARKDOWN, "Posts for 2027"),
                "due_date": _p("string", "Date.", "2027-03-31"),
                **_W,
            },
        ),
        client_op(
            "update_clickup_place",
            "rename_place",
            description="Rename a Space, Folder or List, or describe a List.",
            tags=(STRUCTURE,),
            parallelizable=False,
            input_schema={
                "kind": kind,
                "place": place,
                "name": _p("string", "New name.", "Blog 2027"),
                "description": _p("string", f"Lists only. {_MARKDOWN}", "Posts"),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_place",
            "delete_place",
            description=(
                "Delete a Space, Folder or List with everything in it. Say what it "
                "holds and ask first."
            ),
            tags=(STRUCTURE, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"kind": kind, "place": place, **_W},
        ),
    ]


def _tags() -> List[Operation]:
    tag = _p("string", "Tag name.", "launch", True)
    color = _p("string", "Hex color.", "#5C7CFA")
    return [
        client_op(
            "list_clickup_tags",
            "list_tags",
            description="List the task tags of a Space.",
            tags=(TAGS,),
            input_schema={"space": _SPACE, **_W},
        ),
        client_op(
            "create_clickup_tag",
            "create_tag",
            description="Create a task tag in a Space.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={"space": _SPACE, "name": tag, "color": color, **_W},
        ),
        client_op(
            "update_clickup_tag",
            "update_tag",
            description="Rename or recolor a tag.",
            tags=(TAGS,),
            parallelizable=False,
            input_schema={
                "space": _SPACE,
                "tag": tag,
                "name": _p("string", "New name.", "launch 2027"),
                "color": color,
                **_W,
            },
        ),
        client_op(
            "delete_clickup_tag",
            "delete_tag",
            description="Delete a tag from a Space and all its tasks.",
            tags=(TAGS,),
            parallelizable=False,
            destructive=True,
            input_schema={"space": _SPACE, "tag": tag, **_W},
        ),
    ]


def _time() -> List[Operation]:
    task = _p("string", "Task id or link.", "86b4x2k9m")
    what = _p("string", "What was done.", "Draft")
    return [
        client_op(
            "list_clickup_time",
            "list_time",
            description=(
                "List tracked time with the total: the user's last 30 days, or another "
                "range, people, task, List or Space."
            ),
            tags=(TIME, MAIN),
            input_schema={
                "start": _p("string", "First day.", "2026-12-01"),
                "end": _p("string", "Last day.", "2026-12-31"),
                "people": _p(
                    "array", "Names or emails. Owners and admins only.", ["me"]
                ),
                "task": task,
                "list": _PLACES["list"],
                "space": _PLACES["space"],
                **_W,
            },
        ),
        client_op(
            "add_clickup_time",
            "add_time",
            description="Record time that was worked.",
            tags=(TIME,),
            parallelizable=False,
            input_schema={
                "minutes": _p("integer", "How long.", 90, True),
                "start": _p("string", "When it began.", "2026-12-29T09:00", True),
                "task": task,
                "description": what,
                "billable": _p("boolean", "Default false.", False),
                "person": _p("string", "Someone else: name or email.", "Ada"),
                **_W,
            },
        ),
        client_op(
            "update_clickup_time",
            "update_time",
            description="Change a time entry.",
            tags=(TIME,),
            parallelizable=False,
            input_schema={
                "entry_id": _ENTRY,
                "minutes": _p("integer", "How long.", 60),
                "start": _p("string", "When it began.", "2026-12-29T10:00"),
                "task": task,
                "description": what,
                "billable": _p("boolean", "Billable or not.", True),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_time",
            "delete_time",
            description="Delete a time entry.",
            tags=(TIME,),
            parallelizable=False,
            destructive=True,
            input_schema={"entry_id": _ENTRY, **_W},
        ),
        client_op(
            "start_clickup_timer",
            "start_timer",
            description="Start the user's timer. A running one stops.",
            tags=(TIME, MAIN),
            parallelizable=False,
            input_schema={
                "task": task,
                "description": what,
                "billable": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "stop_clickup_timer",
            "stop_timer",
            description="Stop the user's timer and keep the time.",
            tags=(TIME, MAIN),
            parallelizable=False,
            input_schema={**_W},
        ),
        client_op(
            "get_clickup_timer",
            "get_timer",
            description="See if the user's timer runs, and on what.",
            tags=(TIME,),
            input_schema={**_W},
        ),
    ]


def _goals() -> List[Operation]:
    return [
        client_op(
            "list_clickup_goals",
            "list_goals",
            description="List goals with their targets and progress.",
            tags=(GOALS,),
            input_schema={
                "include_completed": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "get_clickup_goal",
            "get_goal",
            description="Get a goal with its targets.",
            tags=(GOALS,),
            input_schema={"goal_id": _GOAL},
        ),
        client_op(
            "create_clickup_goal",
            "create_goal",
            description="Create a goal.",
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Double the newsletter", True),
                "due_date": _p("string", "Date.", "2027-06-30", True),
                "description": _p("string", "Text.", "From 5,000 to 10,000 readers"),
                "owners": _p("array", "Names or emails. Default: the user.", ["me"]),
                "color": _p("string", "Hex color.", "#5C7CFA"),
                **_W,
            },
        ),
        client_op(
            "update_clickup_goal",
            "update_goal",
            description="Change a goal's name, date, text or owners.",
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "goal_id": _GOAL,
                "name": _p("string", "New name.", "Double the readers"),
                "due_date": _p("string", "Date.", "2027-07-31"),
                "description": _p("string", "Text.", "From 5,000 to 10,000"),
                "add_owners": _p("array", "Names or emails.", ["ada@acme.com"]),
                "remove_owners": _p("array", "Names or emails.", ["ada@acme.com"]),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_goal",
            "delete_goal",
            description="Delete a goal with its targets.",
            tags=(GOALS,),
            parallelizable=False,
            destructive=True,
            input_schema={"goal_id": _GOAL},
        ),
        client_op(
            "add_clickup_goal_target",
            "add_goal_target",
            description="Add a measurable target to a goal.",
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "goal_id": _GOAL,
                "name": _p("string", "Name.", "Readers", True),
                "end": _p("integer", "Value to reach.", 10000, True),
                "type": _p(
                    "string",
                    "number (default), currency, percentage, boolean or automatic "
                    "(tasks done in lists).",
                    "number",
                ),
                "start": _p("integer", "Value now.", 5000),
                "unit": _p("string", "Unit, or currency code.", "readers"),
                "owners": _p("array", "Names or emails. Default: the user.", ["me"]),
                "lists": _p("array", "Lists for automatic.", ["Blog"]),
                **_W,
            },
        ),
        client_op(
            "update_clickup_goal_target",
            "update_goal_target",
            description="Record the current value of a target.",
            tags=(GOALS,),
            parallelizable=False,
            input_schema={
                "target_id": _TARGET,
                "current": _p("integer", "Current value.", 6200, True),
                "note": _p("string", "Note.", "After the January issue"),
            },
        ),
        client_op(
            "delete_clickup_goal_target",
            "delete_goal_target",
            description="Delete a target of a goal.",
            tags=(GOALS,),
            parallelizable=False,
            destructive=True,
            input_schema={"target_id": _TARGET},
        ),
    ]


def _docs() -> List[Operation]:
    return [
        client_op(
            "list_clickup_docs",
            "list_docs",
            description="List Docs, or find them by words in the name.",
            tags=(DOCS, MAIN),
            input_schema={
                "search": _p("string", "Words in the name.", "launch plan"),
                **_PLACES,
                "limit": _LIMIT,
                "page": _NEXT,
                **_W,
            },
        ),
        client_op(
            "get_clickup_doc",
            "get_doc",
            description="Read a Doc with all its pages, or one page.",
            tags=(DOCS, MAIN),
            input_schema={
                "doc": _DOC,
                "page_id": {**_PAGE_ID, "required": False},
                **_W,
            },
        ),
        client_op(
            "create_clickup_doc",
            "create_doc",
            description="Create a Doc, with its text on the first page.",
            tags=(DOCS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Launch plan", True),
                "content": _p("string", _MARKDOWN, "# Launch plan"),
                **_PLACES,
                "private": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "create_clickup_doc_page",
            "create_doc_page",
            description="Add a page to a Doc.",
            tags=(DOCS,),
            parallelizable=False,
            input_schema={
                "doc": _DOC,
                "name": _p("string", "Name.", "Budget", True),
                "content": _p("string", _MARKDOWN, "## Budget"),
                "parent_page": _p("string", "Page to put it under.", ""),
                **_W,
            },
        ),
        client_op(
            "update_clickup_doc_page",
            "update_doc_page",
            description="Replace a page's text, or add to its end or start.",
            tags=(DOCS,),
            parallelizable=False,
            input_schema={
                "doc": _DOC,
                "page_id": _PAGE_ID,
                "content": _p("string", _MARKDOWN, "## Budget\n500 USD"),
                "mode": _p("string", "replace (default), append or prepend.", "append"),
                "name": _p("string", "New name.", "Budget 2027"),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_doc_page",
            "delete_doc_page",
            description="Delete a page of a Doc.",
            tags=(DOCS,),
            parallelizable=False,
            destructive=True,
            input_schema={"doc": _DOC, "page_id": _PAGE_ID, **_W},
        ),
    ]


def _chat() -> List[Operation]:
    who = {
        "channel": _p("string", "Channel name or id.", "marketing"),
        "people": _p("array", "Or people, for a direct message.", ["ada@acme.com"]),
    }
    return [
        client_op(
            "list_clickup_channels",
            "list_channels",
            description="List chat Channels and direct messages, with unread counts.",
            tags=(CHAT,),
            input_schema={
                "unread_only": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
        client_op(
            "list_clickup_messages",
            "list_messages",
            description="Read messages of a Channel or person, or replies to a message.",
            tags=(CHAT,),
            input_schema={
                **who,
                "message_id": _p("string", "Show the replies to this message.", ""),
                "limit": _LIMIT,
                "page": _NEXT,
                **_W,
            },
        ),
        client_op(
            "send_clickup_message",
            "send_chat_message",
            description="Send a chat message to a Channel or people, or reply to one.",
            tags=(CHAT, MAIN),
            parallelizable=False,
            input_schema={
                "text": _p("string", _MARKDOWN, "The post is live.", True),
                **who,
                "reply_to": _p("string", "Id of the message to answer.", ""),
                **_W,
            },
        ),
        client_op(
            "update_clickup_message",
            "update_message",
            description="Change a chat message the user sent.",
            tags=(CHAT,),
            parallelizable=False,
            input_schema={
                "message_id": _MESSAGE,
                "text": _p("string", _MARKDOWN, "The post is live now.", True),
                **_W,
            },
        ),
        client_op(
            "delete_clickup_message",
            "delete_message",
            description="Delete a chat message.",
            tags=(CHAT,),
            parallelizable=False,
            destructive=True,
            input_schema={"message_id": _MESSAGE, **_W},
        ),
        client_op(
            "create_clickup_channel",
            "create_channel",
            description="Create a chat Channel.",
            tags=(CHAT,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "launch-2027", True),
                "topic": _p("string", "Topic.", "The January launch"),
                "people": _p("array", "People to add.", ["ada@acme.com"]),
                "private": _p("boolean", "Default false.", False),
                **_W,
            },
        ),
    ]


def _workspace() -> List[Operation]:
    return [
        client_op(
            "get_clickup_account",
            "get_account",
            description="Who is connected, and the Workspaces they can use.",
            tags=(WORKSPACE,),
            input_schema={},
        ),
        client_op(
            "list_clickup_members",
            "list_members",
            description="List the people of a Workspace.",
            tags=(WORKSPACE, MAIN),
            input_schema={**_W},
        ),
        client_op(
            "list_clickup_templates",
            "list_templates",
            description="List task, List or Folder templates.",
            tags=(WORKSPACE,),
            input_schema={
                "kind": _p("string", "task (default), list or folder.", "task"),
                **_W,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_tasks(),
        *_comments(),
        *_checklists(),
        *_structure(),
        *_tags(),
        *_time(),
        *_goals(),
        *_docs(),
        *_chat(),
        *_workspace(),
    ]
