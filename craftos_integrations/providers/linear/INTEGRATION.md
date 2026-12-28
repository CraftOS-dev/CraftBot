# Linear: Integration Reference

GraphQL at `https://api.linear.app/graphql`. Schema:
`packages/sdk/src/schema.graphql` in github.com/linear/linear. Every query and
change was checked against that schema.

## Essentials

- **Auth.** A personal API key goes into `Authorization` as it is; a sign-in
  token goes as `Bearer`. Sign-in needs the id of an OAuth app registered at
  linear.app/settings/api/applications/new with the callback
  `http://localhost:8765`, in `LINEAR_SHARED_CLIENT_ID`. It is a public client
  (PKCE, no secret). Tokens live 24 hours and are renewed; refresh tokens are
  single use.
- **Identity.** `viewer.id`. It differs per workspace.
- **Errors** come in `errors[]` with any HTTP status, also 200. The text for
  people is in `extensions.userPresentableMessage`.
- **Limits.** 2,500 requests an hour with a key, 5,000 with sign-in, plus a
  complexity budget. `RATELIMITED` arrives with HTTP 400. When the hour is used
  up the action says when to try again.
- **Ids.** Issues take `ENG-123` nearly everywhere. Only `issueBatchUpdate`
  and filters need the UUID, which the client looks up first.
- **Names.** All names of one call are looked up in one request. An exact name
  wins, else the only partial match; several matches are listed.
- **Cycles** cannot be created: Linear makes them from the team's schedule.
- **Trash.** Deleted issues, projects, initiatives and documents go to the
  trash. Issues stay there 30 days.
- **Files.** `fileUpload` gives a signed address and headers that must be
  repeated on the PUT. Files on `uploads.linear.app` need the token.
- **Inbox.** There is no filter for unread, so a page may hold fewer rows than
  `limit`.
- **No listener.** Linear discourages polling and sends events to public
  webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Linear, paste an API key.
2. "What are my open Linear issues?" → `list_linear_issues`
3. "Create an issue in ENG: smoke test, high priority, assigned to me" →
   `create_linear_issue`
4. "Move it to In Progress, add the Bug label and comment 'on it'" →
   `update_linear_issue`, `add_linear_comment`
5. "Attach this screenshot to it" → `upload_file_to_linear`
6. "How is the current sprint going?" → `get_linear_cycle`
7. "Create a project Smoke test with a milestone Beta" →
   `create_linear_project`, `create_linear_milestone`
8. "Write a short launch plan document in that project" →
   `create_linear_document`
9. "What is new in my Linear inbox?" → `list_linear_notifications`
10. "Delete the smoke test issue and project" → `delete_linear_issue`,
    `delete_linear_project`
