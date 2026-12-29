# Asana

Manage tasks, projects and sections, comments, files, status updates,
portfolios, goals, tracked time and the user's inbox.

## Multi-account
- One connected account = one Asana user in one workspace. Every action
  accepts an optional `account`. Omit it to use the primary account.
- `get_asana_account` lists the workspaces the user can use. Pass `workspace`
  (its name) to work in another one.
- Asana's sign-in page uses the browser's session. To add another user, sign
  out of app.asana.com first.

## Essentials
- **Names work** for projects, sections, people, teams, tags, portfolios and
  goals. `me` is the user. Several matches come back as a list: choose one.
- **Tasks need an id or link**, because names repeat. Find the task first.
- **"My tasks"** is `list_asana_tasks` without inputs. It shows open tasks.
- **List or search.** `list_asana_tasks` works on every plan and is always up
  to date. `search_asana_tasks` finds words and combines filters, needs a paid
  plan, and may miss a change of the last minute.
- **Finishing a task** is `update_asana_task` with `completed: true`. Moving a
  card on a board is `set_asana_task_project` with the section.
- **Custom fields** belong to a project. `get_asana_project` shows them with
  their options. Give plain values: `{"Priority": "High"}`.
- **Texts are Markdown.** `description` replaces the whole text: read it
  first, change it, and send all of it.
- **Comments notify** the collaborators of the task. Use `mention` to reach a
  person who is not one of them.
- **Status updates** go to every member of the project. Show the text to the
  user first.
- **Confirm first** before deleting a project (its tasks go too), and before
  posting to other people.
