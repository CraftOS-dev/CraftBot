# Evernote: Integration Reference

Evernote's hosted API at `https://mcp.evernote.com/mcp` (Streamable HTTP,
JSON-RPC 2.0). Tool list: dev.evernote.com/mcp/tools. The legacy EDAM Thrift
API is deprecated and issues no keys or developer tokens to new apps.

## Essentials

- **Connect.** OAuth 2.0 at `accounts.evernote.com`: dynamic client
  registration (`/auth/register`, RFC 7591) is the only way to get a client
  id, so each install registers once and keeps it in `evernote_client.json`.
  Then PKCE S256 as a public client (no secret), scopes
  `read create write delete`, and `resource=https://mcp.evernote.com` on
  both the authorize and token requests (RFC 8707). A failed code exchange
  drops the registration so the next attempt registers afresh.
- **No account chooser.** The authorize endpoint refuses every `prompt`
  value, so a second account needs the user to sign out of Evernote in the
  browser first (`has_chooser=False`).
- **Plans.** Paid plans only (Personal, Professional, Teams, Business).
  Free accounts are refused by Evernote.
- **Tokens.** Access tokens refresh with the refresh token and the
  registered client id (refresh tokens may rotate). Calls refresh ahead of
  expiry and once more on a 401.
- **Identity.** `sub` from `/auth/userinfo` (falling back to the access
  token's claims), lowercased. Email or name is the default nickname.
- **Sessions.** `initialize` once per client (`Mcp-Session-Id` header, the
  negotiated `MCP-Protocol-Version` on every later request), then
  `tools/call`. A 404 on a session id reopens it. Responses arrive as JSON
  or as a short SSE stream. 429 and 5xx are retried after `Retry-After`.
- **Live schemas.** Evernote documents each tool but not every parameter
  name. The client reads `tools/list` once per client and fits each call's
  arguments to the tool's declared properties (our name, else a listed
  alias). Arguments a tool does not declare are dropped and reported as
  `ignored_arguments`, because Evernote rejects undeclared arguments. A
  failed call returns the tool's accepted and required arguments, and
  `extra_fields` passes exact Evernote names through. A tool missing from
  the list (for example `search_tasks` on a business account) is reported
  with the tools that do exist.
- **Results.** `structuredContent` is the result; text parts that only
  repeat it are dropped, and any other text (such as the ENML body) is kept
  beside it.
- **ENML.** Bodies are ENML (XHTML in `<en-note>`, no `class` or `id`).
  `edit_note` splices fragments (`append`, `prepend`, `replace` with an
  exact unique `find`), so the full body is never resent. `enml.py` turns
  text or Markdown into fragments and ENML back into text. The server
  serves its formatting guide at `evernote://enml-guide` (`resources/read`).
- **Composites.** `create_note` makes an empty note, so
  `create_evernote_note` follows it with an `edit_note` append.
  `create_task` takes only label and placement; due date, priority, flag
  and description follow with `update_task`. `create_tag` is flat; nesting
  follows with `edit_tag`. A failed second step is reported in the result
  (`content_error`, `details_error`, `parent_error`) with the first step's
  ids.
- **Attachments.** `start_attachment_upload` (note id, lowercase MD5,
  size) returns a resumable-upload URL on Google Cloud Storage: POST with
  `x-goog-resumable: start` and `x-upload-content-length`, read the session
  URL from `Location`, then PUT the bytes as `application/octet-stream`.
  Skip both when `alreadyUploaded` is true. `finalize_attachment` registers
  the file and returns `enMediaTag`, which an `edit_note` places in the
  body. `get_attachment` returns a short-lived pre-signed download URL.
- **Batches.** `move_notes` takes up to 5 notes per call and
  `update_note_tags` up to 50; larger lists are sent in batches.
- **Not available.** Permanent deletion, notebook and tag deletion,
  sharing, reminders and note history are not in the hosted API. There is
  no change feed, so there is no listener.
