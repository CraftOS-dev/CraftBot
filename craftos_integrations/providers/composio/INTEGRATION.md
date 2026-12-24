# Composio: Integration Reference

Composio Connect at `https://connect.composio.dev/mcp` (Streamable HTTP,
JSON-RPC 2.0) acts as the user's own Composio account. Composio's developer
API (`backend.composio.dev`, `ak_` keys) is for companies that build a product
on Composio, so it is not used. Triggers are the exception to the first
sentence: Composio Connect has none, so they go through `backend.composio.dev`
with a key of the user's own (see Triggers).

## Essentials

- **Connect.** OAuth 2.0, from the metadata at
  `connect.composio.dev/.well-known/oauth-authorization-server`: dynamic
  client registration (`login.composio.dev/oauth2/register`), kept once per
  install in `composio_client.json`; PKCE S256, no client secret; scopes
  `openid profile email offline_access`; and
  `resource=https://connect.composio.dev/mcp` on the authorize and token
  requests (RFC 8707). A failed code exchange drops the registration so the
  next attempt registers afresh. Or the consumer API key (`ck_...`, dashboard
  > AI Clients) in the `x-consumer-api-key` header.
- **Identity.** `sub` from the `id_token`, lowercased; for a key, a
  fingerprint of it. Email, name or the key's last characters are the default
  nickname.
- **Sessions.** `initialize` once per client (`Mcp-Session-Id` and the agreed
  `MCP-Protocol-Version` go on later requests), then `tools/call`. A 404 on a
  session id opens another; a 401 renews the sign-in once.
- **Answers.** One JSON text `{successful, data, error}`, as JSON or a short
  event stream. `successful: false` is an error even with HTTP 200.
- **Arguments** are cut to what the live tool list declares, so a field
  Composio drops does not break a call.
- **No retries on writes.** Reads repeat on 429 and 5xx. Running tools that
  change something, opening a sign-in and changing an account go out once.
- **Tools used.** `COMPOSIO_SEARCH_TOOLS`, `COMPOSIO_GET_TOOL_SCHEMAS`,
  `COMPOSIO_MULTI_EXECUTE_TOOL` (up to 50 tools a call),
  `COMPOSIO_MANAGE_CONNECTIONS`, `COMPOSIO_REMOTE_WORKBENCH` (Python, 4
  minutes) and `COMPOSIO_REMOTE_BASH_TOOL`.
- **Search answers.** One task comes back as 9 to 17 KB, four tasks as 57 KB,
  nearly all of it input schemas. The agent gets at most 14 KB
  (`fit_schemas`): the schemas of the best tools of each task, and one line
  for each other tool.
- **Unknown tool names.** One wrong name in `COMPOSIO_GET_TOOL_SCHEMAS` makes
  the answer an error that still holds the other schemas and the closest
  names; both are kept.
- **App connections.** `COMPOSIO_MANAGE_CONNECTIONS` takes
  `toolkits: [{name, action, account_id?, alias?}]` with `list`, `add`,
  `rename` or `remove`. `add` opens a new sign-in every time, also for a
  connected app, so state is only read with `list`. A result holds `status`,
  `accounts[{id, alias, status, is_default}]`, `redirect_url` and
  `error_message`. Only https links on composio.dev are passed on.
- **No list of all connected apps.** `list` is asked per app, 32 at a time.
  Apps seen connected are remembered per Composio account in
  `composio_apps.json` and asked first, with the most used ones.
- **Reads by name.** `run_composio_read_tools` accepts a tool when the first
  verb in its slug reads (`GMAIL_FETCH_EMAILS`). A slug that does not say
  counts as a write.
- **Catalog.** `apps.json` lists every app: id, name, category, sign-in types,
  whether Composio runs an OAuth app for it, tool count and event count. A running
  CraftBot reads `docs.composio.dev/toolkits.md` once a day for newer apps.
  That table is alphabetical, so the most-used-first order comes from the file.
  Rebuild the file with `python scripts/update_composio_catalog.py`. Logos:
  `https://logos.composio.dev/api/<app id>`.

## Triggers

The path Composio's own command line takes (`composio listen`, read from its
public source). It is not documented for other programs, so it can change.
`triggers.py` holds the REST calls and what is remembered, `listener.py` the
event stream.

- **Approval.** `POST /cli/create-session` with a PKCE challenge gives a page
  (`dashboard.composio.dev/?cliKey=...`) and a six-character code that the page
  shows too. After the user approves, the first `GET /cli/get-session` with the
  verifier returns a user API key (`uak_...`), once. A page is good for ten
  minutes; asking again returns the open one.
- **The key** reaches everything in the user's Composio account. It is kept in
  `composio_triggers.json` in the credentials folder and never sent to the
  page or the agent. Turning triggers off, or disconnecting the account,
  deletes CraftBot's triggers and revokes the key (`POST /api_key_revocation`).
  Only the same Composio account's approval is accepted, compared by email.
- **Project.** `POST /org/consumer/project/resolve` names the project behind
  Composio Connect and the user's id in it. `x-org-id` and `x-project-id` go on
  every request. Someone in several organisations gets the one that holds the
  app accounts CraftBot sees.
- **Ids.** Composio Connect calls an app account by its `word_id`
  (`gmail_red-castle`), this API by its `ca_` id; `GET /connected_accounts`
  gives both.
- **Creating.** `POST /trigger_instances/<EVENT>/upsert` with
  `connected_account_id`, `trigger_config` and `user_id`. Without `user_id` an
  account with two-factor sign-in refuses (code 1221). The same settings give
  the same trigger, so one that was there before CraftBot asked for it is
  remembered as `theirs` and never deleted at Composio.
- **Events** arrive over one WebSocket (the Pusher protocol): address and
  channel from `GET /cli/realtime/credentials`, access from
  `POST /cli/realtime/auth`. Large events come in parts. No public address is
  needed. Nothing is replayed: events are missed while CraftBot is off.
- **Whose events.** The project belongs to the whole organisation, so the
  stream carries colleagues' triggers too. Events of triggers CraftBot did not
  make are dropped.
- **Speed.** A `webhook` event arrives within seconds; a `poll` event when
  Composio next looks (its `polling_interval`, in minutes).
- **Limits.** 4,000 characters of an event reach the agent, short fields
  first. Gmail's raw copies of a message are left out when its text is there. A trigger that fires more than 60 times in an hour is held back for
  the next hour, and the agent hears that once.
- **What the agent does** is the instruction saved with the trigger, only on
  this computer. Without one it tells the user. `format_app_event` in
  `app/integrations.py` words it.
