"""Linear operations: schemas over LinearClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Members and invitations, roles, billing, sign-in rules, the audit log and
  team creation: administration a person does in Linear's settings.
- Creating cycles: Linear makes them from the team's schedule and no longer
  takes new ones.
- Webhooks, OAuth apps, third-party integrations, importers and git
  automation: set up once, in Linear.
- Customers and customer requests, releases, SLAs, triage rules, time
  schedules, templates and agent sessions: products for a few plans with their
  own workflow.
- Roadmaps: Linear replaced them with initiatives.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_ISSUE = _p("string", "Issue: ENG-123 or its link.", "ENG-123", True)
_TEAM = _p("string", "Team key or name.", "ENG")
_PROJECT = _p("string", "Project name, link or id.", "Website relaunch", True)
_INITIATIVE = _p("string", "Initiative name, link or id.", "Grow in Japan", True)
_COMMENT = _p("string", "Comment id.", "5f0c9c1e-8d2a-4b7e-9a63-1f6f3f1c2d10", True)
_LIMIT = _p("integer", "Results to return (max 100).", 30)
_PAGE = _p("string", "next from the previous page.", "")
_HEALTH = _p("string", "onTrack, atRisk or offTrack.", "onTrack")
_MARKDOWN = "Markdown."
_NONE = '"none" clears it.'

_FIELDS = {
    "description": _p("string", _MARKDOWN, "Steps to reproduce: ..."),
    "status": _p("string", "Status of the team.", "In Progress"),
    "assignee": _p("string", f"Name, email or me. {_NONE}", "me"),
    "priority": _p("string", "urgent, high, medium, low or none.", "high"),
    "labels": _p("array", "Label names. Replaces the labels.", ["Bug"]),
    "project": _p("string", f"Project name or link. {_NONE}", "Website relaunch"),
    "milestone": _p("string", f"Milestone of the project. {_NONE}", "Beta"),
    "cycle": _p("string", f"current, next, or a cycle number. {_NONE}", "current"),
    "parent": _p("string", f"Parent issue. {_NONE}", "ENG-100"),
    "estimate": _p("integer", "Points on the team's scale.", 3),
    "due_date": _p("string", f"YYYY-MM-DD. {_NONE}", "2027-01-15"),
}
_ADD = _p("array", "Labels to add, keeping the others.", ["Bug"])
_REMOVE = _p("array", "Labels to take off.", ["Needs info"])

ISSUES = "linear_issues"
COMMENTS = "linear_comments"
PROJECTS = "linear_projects"
INITIATIVES = "linear_initiatives"
CYCLES = "linear_cycles"
LABELS = "linear_labels"
DOCS = "linear_docs"
FILES = "linear_files"
INBOX = "linear_inbox"
WORKSPACE = "linear_workspace"
MAIN = "linear"


def _issues() -> List[Operation]:
    return [
        client_op(
            "list_linear_issues",
            "list_issues",
            description=(
                "List issues by team, assignee, status, label, project, cycle, "
                "priority or date, last changed first. Shows open ones unless status "
                "says otherwise."
            ),
            tags=(ISSUES, MAIN),
            input_schema={
                "team": _TEAM,
                "assignee": _p("string", "Name, email, me or nobody.", "me"),
                "status": _p(
                    "string",
                    "open (default), all, a status name, or a type: triage, backlog, "
                    "unstarted, started, completed, canceled.",
                    "open",
                ),
                "label": _p("string", "Label name.", "Bug"),
                "project": _p("string", "Project name or link.", "Website relaunch"),
                "cycle": _p(
                    "string", "current, next, previous or a number.", "current"
                ),
                "priority": _p(
                    "string", "urgent, high, medium, low or none.", "urgent"
                ),
                "created_after": _p("string", "Date or time.", "2026-12-01"),
                "updated_after": _p("string", "Date or time.", "2026-12-20"),
                "due_before": _p("string", "Date, included.", "2027-01-15"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "search_linear_issues",
            "search_issues",
            description="Find issues by words in the title, description or comments.",
            tags=(ISSUES, MAIN),
            input_schema={
                "text": _p("string", "Words to look for.", "login timeout", True),
                "team": _TEAM,
                "include_comments": _p("boolean", "Default true.", True),
                "include_archived": _p("boolean", "Default false.", False),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_linear_issue",
            "get_issue",
            description=(
                "Get an issue with its description, comments, sub-issues, relations, "
                "files, links and Git branch name."
            ),
            tags=(ISSUES, MAIN),
            input_schema={"issue": _ISSUE},
        ),
        client_op(
            "create_linear_issue",
            "create_issue",
            description=(
                "Create an issue, or a sub-issue with parent. team may be left out "
                "when the user is in one team only."
            ),
            tags=(ISSUES, MAIN),
            parallelizable=False,
            input_schema={
                "title": _p(
                    "string", "Title.", "Login times out on slow networks", True
                ),
                "team": _TEAM,
                **_FIELDS,
            },
        ),
        client_op(
            "create_linear_issues",
            "create_issues",
            description="Create up to 50 issues at once: all of them or none.",
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issues": _p(
                    "array",
                    "One object per issue, with the inputs of create_linear_issue.",
                    [
                        {"title": "Write the brief", "assignee": "me"},
                        {"title": "Review"},
                    ],
                    True,
                    "object",
                ),
                "team": _p("string", "Team of the issues that name none.", "ENG"),
            },
        ),
        client_op(
            "update_linear_issue",
            "update_issue",
            description=(
                "Change an issue: status, assignee, priority, labels, project, cycle, "
                "dates, text, parent or team."
            ),
            tags=(ISSUES, MAIN),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "title": _p("string", "New title.", "Login times out"),
                **_FIELDS,
                "add_labels": _ADD,
                "remove_labels": _REMOVE,
                "new_team": _p("string", "Move the issue to this team.", "OPS"),
            },
        ),
        client_op(
            "update_linear_issues",
            "update_issues",
            description="Make the same change on up to 50 issues.",
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issues": _p("array", "Issues.", ["ENG-123", "ENG-124"], True),
                **{
                    k: _FIELDS[k]
                    for k in (
                        "status",
                        "assignee",
                        "priority",
                        "labels",
                        "project",
                        "cycle",
                        "due_date",
                    )
                },
                "add_labels": _ADD,
                "remove_labels": _REMOVE,
            },
        ),
        client_op(
            "set_linear_issue_archived",
            "set_issue_archived",
            description=(
                "Archive an issue with its sub-issues, or bring an archived or deleted "
                "one back."
            ),
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "archived": _p("boolean", "false brings it back.", True),
            },
        ),
        client_op(
            "delete_linear_issue",
            "delete_issue",
            description=(
                "Move an issue and its sub-issues to the trash. Linear deletes them for "
                "good after 30 days."
            ),
            tags=(ISSUES, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"issue": _ISSUE},
        ),
        client_op(
            "link_linear_issues",
            "link_issues",
            description="Relate two issues.",
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "related_issue": _p("string", "The other issue.", "ENG-124", True),
                "type": _p(
                    "string",
                    "What issue is to the other: blocks, blocked_by, related "
                    "(default), duplicate or similar.",
                    "blocks",
                ),
            },
        ),
        client_op(
            "remove_linear_issue_link",
            "unlink_issues",
            description="Remove a relation between two issues.",
            tags=(ISSUES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "relation_id": _p(
                    "string",
                    "relation_id from get_linear_issue.",
                    "8b1f6c8e-0a5d-4f0b-8f43-6d1f3e0f7a21",
                    True,
                )
            },
        ),
        client_op(
            "get_linear_issue_history",
            "get_issue_history",
            description="What changed on an issue, when and by whom.",
            tags=(ISSUES,),
            input_schema={"issue": _ISSUE, "limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "set_linear_issue_subscription",
            "set_issue_subscription",
            description="Follow an issue or stop following it.",
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "subscribed": _p("boolean", "false stops following.", True),
                "user": _p("string", "Someone else: name or email.", "ada@acme.com"),
            },
        ),
        client_op(
            "set_linear_issue_reminder",
            "remind_about_issue",
            description="Have Linear remind the user about an issue in their inbox.",
            tags=(ISSUES,),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "at": _p("string", "Time in UTC.", "2027-01-05T09:00:00Z", True),
            },
        ),
        client_op(
            "list_linear_views",
            "list_views",
            description="List the saved views (filters) of the workspace.",
            tags=(ISSUES,),
            input_schema={"limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "get_linear_view_issues",
            "get_view_issues",
            description="List the issues that a saved view shows.",
            tags=(ISSUES,),
            input_schema={
                "view": _p("string", "View name or id.", "Open bugs", True),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
    ]


_PLACE = {
    "issue": _p("string", "Issue: ENG-123 or its link.", "ENG-123"),
    "project": _p("string", "Or a project.", "Website relaunch"),
    "initiative": _p("string", "Or an initiative.", "Grow in Japan"),
    "project_update": _p(
        "string", "Or a project update id.", "c0a8b1de-52f4-4f7c-9d3e-6a1b2c3d4e5f"
    ),
}


def _comments() -> List[Operation]:
    return [
        client_op(
            "list_linear_comments",
            "list_comments",
            description=(
                "List comments on an issue, project, initiative or project update."
            ),
            tags=(COMMENTS,),
            input_schema={**_PLACE, "limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "add_linear_comment",
            "add_comment",
            description=(
                "Comment on an issue, project, initiative or project update, or "
                "answer a comment. A person's profile link mentions them."
            ),
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "body": _p("string", _MARKDOWN, "Fixed in the last release.", True),
                **_PLACE,
                "reply_to": _p("string", "Id of the comment to answer.", ""),
            },
        ),
        client_op(
            "update_linear_comment",
            "update_comment",
            description="Change the text of the user's own comment.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                "comment_id": _COMMENT,
                "body": _p("string", _MARKDOWN, "Fixed in 2.4.1.", True),
            },
        ),
        client_op(
            "delete_linear_comment",
            "delete_comment",
            description="Delete a comment.",
            tags=(COMMENTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"comment_id": _COMMENT},
        ),
        client_op(
            "resolve_linear_comment",
            "resolve_comment",
            description="Mark a comment thread as resolved, or open it again.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                "comment_id": _COMMENT,
                "resolved": _p("boolean", "false opens it again.", True),
            },
        ),
        client_op(
            "add_linear_reaction",
            "add_reaction",
            description="React with an emoji to an issue, comment or project update.",
            tags=(COMMENTS,),
            parallelizable=False,
            input_schema={
                "emoji": _p("string", "Emoji or its name.", "+1", True),
                "issue": _PLACE["issue"],
                "comment_id": _p("string", "Or a comment id.", ""),
                "project_update": _PLACE["project_update"],
            },
        ),
    ]


_PROJECT_FIELDS = {
    "summary": _p("string", "One short line, plain text.", "New site and shop"),
    "content": _p("string", f"The full overview. {_MARKDOWN}", "## Goals"),
    "status": _p("string", "Project status.", "In Progress"),
    "lead": _p("string", f"Name, email or me. {_NONE}", "me"),
    "members": _p("array", "Names or emails. Replaces the list.", ["ada@acme.com"]),
    "teams": _p("array", "Team keys or names. Replaces the list.", ["ENG"]),
    "priority": _p("string", "urgent, high, medium, low or none.", "high"),
    "start_date": _p("string", "YYYY-MM-DD.", "2027-01-04"),
    "target_date": _p("string", "YYYY-MM-DD.", "2027-03-31"),
}


def _projects() -> List[Operation]:
    return [
        client_op(
            "list_linear_projects",
            "list_projects",
            description="List projects with status, health, progress, lead and dates.",
            tags=(PROJECTS, MAIN),
            input_schema={
                "search": _p("string", "Part of the name.", "website"),
                "team": _TEAM,
                "lead": _p("string", "Name, email or me.", "me"),
                "status": _p(
                    "string",
                    "Status name, or backlog, planned, started, paused, completed, "
                    "canceled.",
                    "started",
                ),
                "initiative": _p("string", "Initiative name.", "Grow in Japan"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_linear_project",
            "get_project",
            description=(
                "Get a project with its overview, milestones, last updates, members, "
                "documents and links."
            ),
            tags=(PROJECTS, MAIN),
            input_schema={"project": _PROJECT},
        ),
        client_op(
            "create_linear_project",
            "create_project",
            description="Create a project.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Website relaunch", True),
                **_PROJECT_FIELDS,
                "initiative": _p(
                    "string", "Add it to this initiative.", "Grow in Japan"
                ),
            },
        ),
        client_op(
            "update_linear_project",
            "update_project",
            description="Change a project's status, lead, dates, members or text.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "New name.", "Website 2027"),
                **_PROJECT_FIELDS,
            },
        ),
        client_op(
            "delete_linear_project",
            "delete_project",
            description="Move a project to the trash. Its issues stay.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT},
        ),
        client_op(
            "restore_linear_project",
            "restore_project",
            description="Bring a deleted or archived project back.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project_id": _p(
                    "string",
                    "Project id.",
                    "0a3f7f5e-3f0c-4ab1-8f0e-0d5d2d7b9c11",
                    True,
                )
            },
        ),
        client_op(
            "list_linear_project_updates",
            "list_project_updates",
            description="Read status updates of one project or of all projects.",
            tags=(PROJECTS,),
            input_schema={
                "project": _p(
                    "string", "Project name, link or id.", "Website relaunch"
                ),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "post_linear_project_update",
            "post_project_update",
            description="Post a status update that the project's followers receive.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "body": _p("string", _MARKDOWN, "The shop is ready for testing.", True),
                "health": _HEALTH,
            },
        ),
        client_op(
            "create_linear_milestone",
            "create_milestone",
            description="Add a milestone to a project.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "Name.", "Beta", True),
                "target_date": _p("string", "YYYY-MM-DD.", "2027-02-15"),
                "description": _p("string", _MARKDOWN, "Open to 20 customers"),
            },
        ),
        client_op(
            "update_linear_milestone",
            "update_milestone",
            description="Change a milestone.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "milestone_id": _p(
                    "string",
                    "Id from get_linear_project.",
                    "7d4c1b0a-9e8f-4d6c-b5a4-3f2e1d0c9b8a",
                    True,
                ),
                "name": _p("string", "New name.", "Public beta"),
                "target_date": _p("string", "YYYY-MM-DD.", "2027-02-28"),
                "description": _p("string", _MARKDOWN, "Open to everyone"),
            },
        ),
        client_op(
            "delete_linear_milestone",
            "delete_milestone",
            description="Delete a milestone. Its issues stay in the project.",
            tags=(PROJECTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "milestone_id": _p(
                    "string",
                    "Id from get_linear_project.",
                    "7d4c1b0a-9e8f-4d6c-b5a4-3f2e1d0c9b8a",
                    True,
                )
            },
        ),
    ]


_INITIATIVE_FIELDS = {
    "summary": _p("string", "One short line, plain text.", "Open the Tokyo office"),
    "content": _p("string", f"The full text. {_MARKDOWN}", "## Why"),
    "status": _p(
        "string", "Proposed, Planned, Active, Completed or Canceled.", "Active"
    ),
    "owner": _p("string", "Name, email or me.", "me"),
    "target_date": _p("string", "YYYY-MM-DD.", "2027-06-30"),
}


def _initiatives() -> List[Operation]:
    return [
        client_op(
            "list_linear_initiatives",
            "list_initiatives",
            description="List initiatives: the goals above projects.",
            tags=(INITIATIVES,),
            input_schema={
                "status": _INITIATIVE_FIELDS["status"],
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_linear_initiative",
            "get_initiative",
            description="Get an initiative with its projects, updates and documents.",
            tags=(INITIATIVES,),
            input_schema={"initiative": _INITIATIVE},
        ),
        client_op(
            "create_linear_initiative",
            "create_initiative",
            description="Create an initiative.",
            tags=(INITIATIVES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Grow in Japan", True),
                **_INITIATIVE_FIELDS,
            },
        ),
        client_op(
            "update_linear_initiative",
            "update_initiative",
            description="Change an initiative.",
            tags=(INITIATIVES,),
            parallelizable=False,
            input_schema={
                "initiative": _INITIATIVE,
                "name": _p("string", "New name.", "Grow in Asia"),
                **_INITIATIVE_FIELDS,
            },
        ),
        client_op(
            "delete_linear_initiative",
            "delete_initiative",
            description="Move an initiative to the trash. Its projects stay.",
            tags=(INITIATIVES,),
            parallelizable=False,
            destructive=True,
            input_schema={"initiative": _INITIATIVE},
        ),
        client_op(
            "set_linear_initiative_project",
            "set_initiative_project",
            description="Put a project into an initiative, or take it out.",
            tags=(INITIATIVES,),
            parallelizable=False,
            input_schema={
                "initiative": _INITIATIVE,
                "project": _PROJECT,
                "included": _p("boolean", "false takes it out.", True),
            },
        ),
        client_op(
            "post_linear_initiative_update",
            "post_initiative_update",
            description="Post a status update on an initiative.",
            tags=(INITIATIVES,),
            parallelizable=False,
            input_schema={
                "initiative": _INITIATIVE,
                "body": _p("string", _MARKDOWN, "Two of five projects are done.", True),
                "health": _HEALTH,
            },
        ),
    ]


def _cycles() -> List[Operation]:
    return [
        client_op(
            "list_linear_cycles",
            "list_cycles",
            description="List a team's cycles (sprints) with dates and progress.",
            tags=(CYCLES,),
            input_schema={"team": _TEAM, "limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "get_linear_cycle",
            "get_cycle",
            description=(
                "Get a cycle with its issues, and the points planned and done. The "
                "current one unless cycle says otherwise."
            ),
            tags=(CYCLES, MAIN),
            input_schema={
                "cycle": _p(
                    "string",
                    "current (default), next, previous or a number.",
                    "current",
                ),
                "team": _TEAM,
            },
        ),
        client_op(
            "update_linear_cycle",
            "update_cycle",
            description="Change a cycle's name, description or dates.",
            tags=(CYCLES,),
            parallelizable=False,
            input_schema={
                "cycle": _p("string", "current, next or a number.", "next", True),
                "team": _TEAM,
                "name": _p("string", "Name.", "Launch week"),
                "description": _p("string", "What the cycle is for.", "Ship the shop"),
                "starts_at": _p("string", "Time in UTC.", "2027-01-11T00:00:00Z"),
                "ends_at": _p("string", "Time in UTC.", "2027-01-25T00:00:00Z"),
            },
        ),
    ]


def _labels() -> List[Operation]:
    label = _p("string", "Label name or id.", "Bug", True)
    where = _p("string", "Team, when several teams have this label.", "ENG")
    return [
        client_op(
            "list_linear_labels",
            "list_labels",
            description="List labels: a team's with the workspace's, or all of them.",
            tags=(LABELS,),
            input_schema={
                "team": _TEAM,
                "search": _p("string", "Part of the name.", "bug"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "create_linear_label",
            "create_label",
            description="Create a label for a team, or for the whole workspace.",
            tags=(LABELS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Customer request", True),
                "team": _p("string", "Team. Omit for the whole workspace.", "ENG"),
                "color": _p("string", "Hex color.", "#EB5757"),
                "description": _p("string", "What it means.", "Asked by a customer"),
                "group": _p("string", "Label group to put it in.", "Type"),
            },
        ),
        client_op(
            "update_linear_label",
            "update_label",
            description="Rename or recolor a label.",
            tags=(LABELS,),
            parallelizable=False,
            input_schema={
                "label": label,
                "name": _p("string", "New name.", "Defect"),
                "color": _p("string", "Hex color.", "#EB5757"),
                "description": _p("string", "What it means.", "Something is broken"),
                "team": where,
            },
        ),
        client_op(
            "delete_linear_label",
            "delete_label",
            description="Delete a label and take it off every issue.",
            tags=(LABELS,),
            parallelizable=False,
            destructive=True,
            input_schema={"label": label, "team": where},
        ),
    ]


def _docs() -> List[Operation]:
    document = _p("string", "Document title, link or id.", "Launch plan", True)
    return [
        client_op(
            "list_linear_documents",
            "list_documents",
            description="List documents, or find them by words in their text.",
            tags=(DOCS, MAIN),
            input_schema={
                "search": _p("string", "Words to look for.", "pricing"),
                "project": _p("string", "Only this project.", "Website relaunch"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_linear_document",
            "get_document",
            description="Read a document with its comments.",
            tags=(DOCS, MAIN),
            input_schema={"document": document},
        ),
        client_op(
            "create_linear_document",
            "create_document",
            description="Write a document in a project, issue, initiative or team.",
            tags=(DOCS,),
            parallelizable=False,
            input_schema={
                "title": _p("string", "Title.", "Launch plan", True),
                "content": _p("string", _MARKDOWN, "# Launch plan"),
                "project": _p("string", "Project name or link.", "Website relaunch"),
                "issue": _p("string", "Or an issue.", "ENG-123"),
                "initiative": _p("string", "Or an initiative.", "Grow in Japan"),
                "team": _p("string", "Or a team.", "ENG"),
            },
        ),
        client_op(
            "update_linear_document",
            "update_document",
            description=(
                "Change a document. content replaces the whole text, so read it first "
                "and send all of it."
            ),
            tags=(DOCS,),
            parallelizable=False,
            input_schema={
                "document": document,
                "title": _p("string", "New title.", "Launch plan 2027"),
                "content": _p("string", _MARKDOWN, "# Launch plan"),
                "project": _p("string", "Move it to this project.", "Website relaunch"),
            },
        ),
        client_op(
            "delete_linear_document",
            "delete_document",
            description="Move a document to the trash.",
            tags=(DOCS,),
            parallelizable=False,
            destructive=True,
            input_schema={"document": document},
        ),
    ]


def _files() -> List[Operation]:
    return [
        client_op(
            "attach_link_to_linear_issue",
            "attach_link",
            description=(
                "Attach a web page to an issue. Links to GitHub, Slack, Figma and "
                "other tools show their details."
            ),
            tags=(FILES,),
            parallelizable=False,
            input_schema={
                "issue": _ISSUE,
                "url": _p("string", "Address.", "https://acme.com/report", True),
                "title": _p("string", "Title to show.", "Error report"),
            },
        ),
        client_op(
            "upload_file_to_linear",
            "upload_file",
            description=(
                "Upload a local file and attach it to an issue. The answer has "
                "Markdown that puts the file into a description or comment."
            ),
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "Path.", "C:/Users/me/Pictures/error.png", True),
                "issue": _p("string", "Issue to attach it to.", "ENG-123"),
                "title": _p("string", "Title to show.", "Screenshot of the error"),
            },
        ),
        client_op(
            "download_linear_file",
            "download_file",
            description="Save a file that is kept in Linear to a local folder.",
            tags=(FILES,),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "url": _p(
                    "string",
                    "Address on uploads.linear.app.",
                    "https://uploads.linear.app/6db02bb9/473b/d20adbea",
                    True,
                ),
                "folder": _p("string", "Folder.", "C:/Users/me/Downloads", True),
                "name": _p("string", "File name to use.", "error.png"),
            },
        ),
        client_op(
            "delete_linear_attachment",
            "delete_attachment",
            description="Take a file or link off an issue.",
            tags=(FILES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "attachment_id": _p(
                    "string",
                    "Id from get_linear_issue.",
                    "3c2b1a09-8f7e-4d5c-b6a7-9e8d7c6b5a40",
                    True,
                )
            },
        ),
    ]


def _inbox() -> List[Operation]:
    one = {
        "notification_id": _p(
            "string", "Id from the inbox.", "e1d2c3b4-a5f6-4789-90ab-cdef01234567"
        ),
        "issue": _p("string", "Or all about this issue.", "ENG-123"),
    }
    return [
        client_op(
            "list_linear_notifications",
            "list_notifications",
            description=(
                "Read the user's Linear inbox: assignments, mentions, comments, "
                "status changes and reminders."
            ),
            tags=(INBOX, MAIN),
            input_schema={
                "unread_only": _p("boolean", "Default true.", True),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "mark_linear_notifications",
            "mark_notifications",
            description="Mark inbox notifications as read or unread.",
            tags=(INBOX,),
            parallelizable=False,
            input_schema={
                **one,
                "read": _p("boolean", "false marks them unread.", True),
            },
        ),
        client_op(
            "snooze_linear_notifications",
            "snooze_notifications",
            description="Hide inbox notifications until a later time.",
            tags=(INBOX,),
            parallelizable=False,
            input_schema={
                "until": _p("string", "Time in UTC.", "2027-01-05T09:00:00Z", True),
                **one,
            },
        ),
    ]


def _workspace() -> List[Operation]:
    return [
        client_op(
            "get_linear_account",
            "get_account",
            description="Who is connected, in which workspace and teams.",
            tags=(WORKSPACE,),
            input_schema={},
        ),
        client_op(
            "list_linear_teams",
            "list_teams",
            description="List the teams of the workspace.",
            tags=(WORKSPACE, MAIN),
            input_schema={"limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "get_linear_team",
            "get_team",
            description=(
                "Get a team's statuses, labels, members, projects and current cycle."
            ),
            tags=(WORKSPACE, MAIN),
            input_schema={"team": _p("string", "Team key or name.", "ENG", True)},
        ),
        client_op(
            "list_linear_users",
            "list_users",
            description="List or find people in the workspace.",
            tags=(WORKSPACE, MAIN),
            input_schema={
                "search": _p("string", "Part of a name or email.", "ada"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_issues(),
        *_comments(),
        *_projects(),
        *_initiatives(),
        *_cycles(),
        *_labels(),
        *_docs(),
        *_files(),
        *_inbox(),
        *_workspace(),
    ]
