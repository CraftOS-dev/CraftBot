# ClickUp: Integration Reference

REST API at `https://api.clickup.com/api`: `/v2` for most things, `/v3` for
Docs, chat and moving tasks. Specs: `clickup-api-v2-reference.json` and
`ClickUp_PUBLIC_API_V3.yaml` under developer.clickup.com/openapi. Every request
was checked against them.

## Essentials

- **Auth.** A personal token (`pk_...`, never expires) goes into
  `Authorization` as it is; a sign-in token goes as `Bearer`. Sign-in needs an
  app from ClickUp's Settings, Apps, with the redirect `http://localhost:8765`,
  in `CLICKUP_SHARED_CLIENT_ID` and `CLICKUP_SHARED_CLIENT_SECRET`. Its tokens
  do not expire either.
- **Identity.** `GET /v2/user` plus the Workspace chosen at connect.
- **401 has two meanings.** `ECODE` OAUTH_025, 019, 021, 017 and 077: the token
  is dead. Any other code: the user has no access to that one thing.
- **Limits.** 100 requests a minute per token (1,000 on Business Plus). The
  client waits for `X-RateLimit-Reset`, at most a minute.
- **"team" is the Workspace**, and in task filters "project" is the Folder.
- **Task ids.** `86b4x2k9m`, or a custom id such as `ENG-12`, which needs
  `custom_task_ids=true` and `team_id`. Merge, move, relations and timers take
  the plain id only, so the client looks it up.
- **Structure.** There is no search by name. The client reads the whole tree
  (one call, then two per Space) and keeps it for five minutes.
- **Dates** are milliseconds. A day without a time is 4 in the morning, in the
  time zone of this computer.
- **Custom fields.** Dropdowns store an option id and return its position.
  Labels store ids. Dates carry `value_options.time`. On the Free plan every
  field that is set counts against a limit of 60 for the Workspace.
- **Comments** come 25 to a page; the next page needs the date and id of the
  last one.
- **Documented as required, but not needed.** For a change to a comment, a
  time entry, a dependency or a Space the spec lists every field as required.
  ClickUp accepts the changed ones alone. `null` empties a date or priority.
- **Comments on a List** are plain text; the others take Markdown.
- **Goals** are sent whole, so the client reads the goal before a change.
- **No listener.** ClickUp sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, ClickUp, paste an API token.
2. "Show me my ClickUp Spaces and Lists" → `get_clickup_structure`
3. "Create a List called Smoke test in <Space>, and a task in it due tomorrow,
   assigned to me, high priority" → `create_clickup_list`,
   `create_clickup_task`
4. "Add a checklist with three items and check the first" →
   `add_clickup_checklist`, `update_clickup_checklist_item`
5. "Comment 'on it' and attach this file" → `add_clickup_comment`,
   `attach_file_to_clickup_task`
6. "Start my timer on that task, then stop it" → `start_clickup_timer`,
   `stop_clickup_timer`
7. "Write a Doc called Launch plan in that Space" → `create_clickup_doc`
8. "What are my open tasks this week?" → `list_clickup_tasks`
9. "Send me a direct message in ClickUp chat" → `send_clickup_message`
10. "Delete the Smoke test List" → `delete_clickup_place`
