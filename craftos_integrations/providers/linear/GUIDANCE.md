# Linear

Plan and track work: issues, comments, projects, initiatives, cycles,
documents, labels and the user's inbox.

## Multi-account
- One connected account = one Linear user in one workspace. Every action
  accepts an optional `account`. Omit it to use the primary account.
- Linear's sign-in page lets the user choose the workspace. With API keys,
  each workspace has its own key.

## Essentials
- **Names work.** Teams, people, statuses, labels, projects and cycles are
  given by name ("ENG", "Ada", "In Progress"). `me` is the user. A wrong name
  answers with the names there are: use one of those.
- **Issues are ENG-123.** A link works too. Always give the user this id and
  the link.
- **"My issues"** is `list_linear_issues` with `assignee: me`. It shows open
  issues only; `status: all` or `completed` shows the others.
- **Statuses belong to a team.** `get_linear_team` lists them, with labels,
  members and the current cycle.
- **Search before you create.** `search_linear_issues` finds an issue that
  exists already.
- **Many at once.** `create_linear_issues` and `update_linear_issues` take up
  to 50. Use them for lists instead of one call per issue.
- **Labels.** `labels` replaces all labels. To keep the others use
  `add_labels` and `remove_labels`.
- **Texts are Markdown.** `description` and `content` replace the whole text:
  read it first, change it, and send all of it.
- **Pictures in a text.** `upload_file_to_linear` returns Markdown to put into
  a description or comment.
- **Sprint questions.** `get_linear_cycle` gives the current cycle with its
  issues and points.
- **Status reports.** `list_linear_project_updates` reads them;
  `post_linear_project_update` sends one to every follower, so show the text
  to the user first.
- **Confirm first** before deleting, before changing many issues, and before
  posting an update that others receive.
