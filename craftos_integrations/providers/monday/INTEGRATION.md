# monday.com: Integration Reference

monday.com platform API: GraphQL at `https://api.monday.com/v2`, files at
`https://api.monday.com/v2/file`. Docs: developer.monday.com (every page is
also served as Markdown by adding `.md`; index at
developer.monday.com/api-reference/llms.txt).

## Essentials

- **Version.** `API-Version: 2026-10` on every request. monday ships a
  version each quarter and will reject calls without the header (announced
  November 2026). Move the pin deliberately; `current` changes under you.
- **Connect (token).** The user's personal API token: profile picture >
  Developers > API token > Show (admins also: Administration > Connections >
  Personal API token). Sent as `Authorization: <token>` with no prefix. It
  has the user's full permissions and does not expire; regenerating it
  invalidates the old one.
- **Connect (OAuth).** OAuth 2.1 with a registered monday app:
  `auth.monday.com/oauth2/authorize` with PKCE S256 (mandatory) and
  `force_install_if_needed=true`, token at
  `auth.monday.com/oauth_ms/oauth/token` with the client secret
  (`client_secret_post`/`basic` only, so a shipped secret is required).
  Access tokens expire (`expires_in`), sent as `Bearer`; refresh tokens
  rotate and are single use, and reusing one revokes the grant, so
  refreshes are serialized and the new token is saved at once. Redirect
  `http://localhost:8765` is allowed (HTTP only for localhost). Enabled
  when `MONDAY_SHARED_CLIENT_ID` and `MONDAY_SHARED_CLIENT_SECRET` are set;
  `auth_type` is `token` until then. The DCR endpoint
  (`/oauth_ms/oauth/register`) is for MCP dynamic connectors and needs
  per-account admin approval, so it is not used.
- **Identity.** `me { id account { id } }` → `<account id>:<user id>`,
  lowercased. Email is the default nickname. `account.tier` is stored: it
  sets the listener interval.
- **Errors.** HTTP 200 with `errors[].extensions.code`. Retried after
  `retry_in_seconds` or `Retry-After`: `COMPLEXITY_BUDGET_EXHAUSTED`,
  minute, concurrency and IP limits, 429 and 5xx. `DAILY_LIMIT_EXCEEDED`
  is reported (resets at midnight UTC): Free 200 calls a day, Basic and
  Standard 1,000, Pro 10,000, Enterprise 25,000. Partial data with errors
  is returned with `warnings`.
- **GraphQL variables.** Every value goes through variables. Non-null
  variables (`ID!`) are used wherever a value is always sent, since a
  nullable variable cannot fill a non-null argument.
- **Schema check.** monday publishes its schema at
  `https://api.monday.com/v2/get_schema?format=sdl&version=2026-10`. Every
  document in `client.py` was validated against it with graphql-core
  (fields, argument and variable types, enum values). Re-run that check
  when moving the version pin: fields get renamed between versions (2026-10
  dropped `User.is_admin`, `enabled` and `is_guest` for `kind` and
  `status`).
- **Column values.** `column_values` is a JSON string keyed by column id.
  The client maps column titles to ids (`boards { columns }`, cached two
  minutes) and plain values to each type's JSON: status `{"label"}` or
  `{"index"}`, dropdown `{"labels"}`, date `{"date","time"}`, timeline
  `{"from","to"}`, people `{"personsAndTeams":[{"id","kind":"person"}]}`
  (emails and names looked up with `users`), checkbox `{"checked":"true"}`,
  email, link, long text, rating, hour, tags (`create_or_get_tag`),
  board relation and dependency `{"item_ids"}`. `null` clears a column
  (`""` for text and numbers, `{"clear_all": true}` for files).
- **Items.** `boards { items_page(limit, query_params) }` then
  `next_items_page(cursor)`. Group, name and assigned-to-me filters are
  query rules; `where` (exact text by column title) is checked by the
  client over up to five pages. `search_monday_items` runs one request
  over the 10 most recently used boards.
- **Columns with labels.** `create_status_column` (labels need a color
  and index; colors cycle through monday's named palette) and
  `create_dropdown_column`; other types use `create_column`.
- **Files.** GraphQL multipart: form field `query` holds the mutation with
  `$file: File!`, form field `variables[file]` holds the bytes. Up to 500
  MB. Downloads use `assets { public_url }` (valid one hour, no auth).
- **Docs.** `docs { blocks { type content } }`, where block content is JSON
  with `deltaFormat` inserts. Writing uses `create_doc` and
  `add_content_to_doc_from_markdown`. A doc link shows its `object_id`;
  reads try `ids` then `object_ids`.
- **Listener.** Polls; webhooks would need a public URL. One request per
  check carries `notifications(since)` and
  `boards(ids) { activity_logs(from) }`. Activity `created_at` is 17-digit
  (1e-7 s). Interval by plan (Free 30 min, Basic and Standard 10, Pro and
  Enterprise 5) unless `check_minutes` is set. Each check re-reads two
  minutes back and skips ids already reported. The user's own changes are
  skipped unless `include_my_changes`.
