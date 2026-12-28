# Asana: Integration Reference

REST API at `https://app.asana.com/api/1.0`. Spec: `defs/asana_oas.yaml` in
github.com/Asana/openapi. Every request was checked against it.

## Essentials

- **Auth.** Bearer token: a personal access token from
  app.asana.com/0/my-apps, or a sign-in. Sign-in needs an app from the same
  page with the redirect `http://localhost:8765` and full permissions, in
  `ASANA_SHARED_CLIENT_ID` and `ASANA_SHARED_CLIENT_SECRET`. Its tokens live
  one hour and are renewed.
- **Identity.** `GET /users/me` (`gid`) plus the workspace chosen at connect.
- **Everything is wrapped** in `data`, both ways, and an answer holds only the
  fields named in `opt_fields`.
- **Ids are numbers as text** (`gid`). They are too large for JavaScript
  numbers. Custom ids such as `ENG-12` have their own address.
- **Names** are looked up with `typeahead`. People may also be given as `me`
  or an email, which Asana takes directly.
- **Limits.** 150 requests a minute on free plans, 1,500 on paid ones, 60 for
  search. `Retry-After` is followed.
- **Plans.** 402 means a paid feature: search, custom fields, portfolios,
  goals, start dates, time tracking.
- **Search** has no pages, returns 100 at most and lags behind changes a
  little, so plain lists use the task endpoints.
- **Rich text** is XML with few tags; anything else is refused. `_rich.py`
  turns Markdown into it. Headings and rules work in task descriptions only.
- **Dates.** `due_on` is a day, `due_at` a time.
- **Copies and templates** run as jobs. The new id is known at once, the
  content follows.
- **Files.** 100 MB each. The download address is signed and gets no token.
- **No listener.** Webhooks need a public address, and the inbox can be read
  with `list_asana_notifications`.

## Live smoke checklist

1. Connect: Settings, Integrations, Asana, paste a token.
2. "What are my open Asana tasks?" → `list_asana_tasks`
3. "Create a project Smoke test in <team> with To do, Doing and Done, as a
   board" → `create_asana_project`
4. "Add a task there, due Friday, assigned to me, with a short description" →
   `create_asana_task`
5. "Move it to Doing and comment 'on it'" → `set_asana_task_project`,
   `add_asana_comment`
6. "Attach this file to it" → `upload_file_to_asana`
7. "Mark it done" → `update_asana_task`
8. "Post an on-track update on the project" → `post_asana_status_update`
9. "What is new in my Asana inbox?" → `list_asana_notifications`
10. "Delete the Smoke test project" → `delete_asana_project`
