# ClickUp

Manage tasks, checklists, comments, Lists and Folders, time tracking, goals,
Docs and chat.

## Multi-account
- One connected account = one ClickUp user in one Workspace. Every action
  accepts an optional `account`. Omit it to use the primary account.
- `get_clickup_account` lists the Workspaces the user can use. Pass
  `workspace` (its name) to work in another one.

## Essentials
- **Where things are.** Workspace, then Space, then Folder (optional), then
  List, then task. `get_clickup_structure` shows it all.
- **Names work.** Lists, Folders, Spaces and people are given by name. `me` is
  the user. When a name is used twice, write the path: "Marketing / Blog". A
  wrong name answers with the names there are.
- **"My tasks"** is `list_clickup_tasks` with `assignee: me`. It shows open
  tasks only; set `include_closed` for the others.
- **Finding a task.** ClickUp cannot search. `words` looks at the names of the
  last 1,000 changed tasks. Add a List or Space to look further back.
- **Statuses and custom fields belong to a List.** `get_clickup_list` shows
  both. Use a status exactly as it is written there.
- **Custom fields** take plain values: `{"Channel": "Newsletter", "Budget":
  500}`.
- **Dates** are `2027-01-15`, or `2027-01-15T14:00` when a time matters.
- **Texts are Markdown.** `description` replaces the whole text: read it
  first, change it, and send all of it. Doc pages can also `append`.
- **Time.** `start_clickup_timer` and `stop_clickup_timer` for work now,
  `add_clickup_time` for work done before.
- **Chat or comment.** A message about one task belongs in a comment. Use
  `send_clickup_message` for Channels and people.
- **Confirm first** before deleting a Space, Folder or List (all tasks in it
  go too), before merging tasks, and before messaging other people.
