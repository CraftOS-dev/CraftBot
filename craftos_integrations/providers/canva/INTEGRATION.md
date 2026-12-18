# Canva: Integration Reference

Canva's hosted MCP server at `https://mcp.canva.com/mcp` (Streamable HTTP,
JSON-RPC 2.0). It acts as the person's own Canva account, inside their
permissions, plan and Canva AI allowance. Docs: canva.dev/docs/mcp
(tools, rate limits, best practices, usage policy).

## Essentials

- **Connect.** OAuth 2.0 at `mcp.canva.com` (metadata at
  `/.well-known/oauth-authorization-server`): dynamic client registration
  (`/register`, RFC 7591), kept once per install in `canva_client.json`.
  Then PKCE S256 as a public client (no secret), every scope the server
  lists (`profile:read`, `design:*`, `folder:*`, `asset:*`, `comment:*`,
  `brandtemplate:*`, `brandkit:read`, `help:answers:*`), and
  `resource=https://mcp.canva.com/mcp` on the authorize and token requests
  (RFC 8707). Authorize forwards to Canva's own consent page
  (`canva.com/api/oauth/authorize`). The loopback redirect
  `http://localhost:8765` is accepted. A failed code exchange drops the
  registration so the next attempt registers afresh. Canva's docs also
  describe a Developer Portal app (client id and secret) for MCP; dynamic
  registration needs none.
- **No account chooser.** Sign-in uses the browser's canva.com session, so
  a second account needs the user to sign out there first
  (`has_chooser=False`).
- **Identity.** `get-logged-in-account-details` right after sign-in:
  `id` (lowercased) is the identity, `name` the default nickname, `team_id`
  kept beside them.
- **Tokens.** Access tokens refresh with the refresh token and the
  registered client id (refresh tokens may rotate). Calls refresh ahead of
  expiry and once more on a 401.
- **Sessions.** `initialize` once per client (`Mcp-Session-Id` and the
  negotiated `MCP-Protocol-Version` on later requests), then `tools/call`.
  A 404 on a session id reopens it. Responses arrive as JSON or as a short
  SSE stream. Client timeout 120 s (Canva asks for at least 60 s).
- **No retries on writes.** Reads retry 429 and 5xx with bounded
  exponential backoff (Retry-After when given). Writes go out once: a lost
  response must not create a second design, comment or upload.
- **Two tool generations.** Canva serves different tool sets per client
  and plan and asks clients to read `tools/list`. Each operation uses the
  first tool its step offers:

  | Step | Newer | Older |
  |------|-------|-------|
  | Create from a brief | `create-design` → `get-create-design-async-job` | `generate-design` → `create-design-from-candidate` |
  | Design details | `get-design` | `read-design` |
  | Design content | `read-design` (`filter`, `transaction_id`) | `get-design-content` |
  | Open an edit | `read-design` with `open_transaction: true` | `start-editing-transaction` |
  | Apply edits | `edit-design` with `finalize: keep_open` | `perform-editing-operations` |
  | Save / discard | `edit-design` with `finalize: commit` / `cancel` | `commit-` / `cancel-editing-transaction` |
  | Draft preview | `read-design` with `filter.fields: [thumbnails]` | `get-design-thumbnail` |

  (The legacy tools say "do not call when create-design is available",
  so the newer tool always wins.)
- **Arguments.** Tools with declared properties get exactly those
  arguments (others are reported as `ignored_arguments`); a failed call
  returns the accepted and required arguments. Every call carries a short
  `user_intent`, which Canva asks clients to send.
- **Jobs.** `create-design` and `separate-image-layers` return `job_id`,
  `continuation_token` and `polling_policy.wait_seconds`; poll with the
  latest token, never sooner than the wait (`polled_too_early`
  otherwise). `generate-image` returns `jobId`; poll
  `get-generate-image-job` (`PENDING`, `SUCCESS`, `FAILURE` with
  `failureType`). `export-design`, `resize-design`, `merge-designs` and
  `autofill-design` wait server side (about a minute) and return a `job`
  with its result. The client remembers each job's kind and token, so
  `check_canva_job` needs only the id.
- **Uploads.** `create-upload-url` returns a single-use `uploadUrl`; POST
  the raw bytes with `Content-Type: application/octet-stream` (no multipart,
  base64 or JSON). The reply names `mediaId` (images), `videoId` or `fileId`
  (documents). Public https files: `upload-asset-from-url`.
- **Edits.** Element ids come from opening the edit, never from the
  content read. Operations: `replace_text`, `find_and_replace_text` (on
  responsive pages), `update_fill` and `insert_fill` (by `asset_id`),
  `delete_element`, `update_title` and more per the live schema. Check
  `edit_operation_results[].status`.
- **Exports.** `format` object (`type` pdf, png, jpg, gif, pptx or mp4,
  plus `pages`, `quality`, `export_quality`, `size`, `width`, `height`,
  `lossless`, `transparent_background`, `as_single_image`); a setting the
  live schema declares at the top level goes there instead. Links in
  `job.urls[]` are signed and expire, so the client downloads them at
  once when given a folder. Free plans export at standard quality; premium
  elements fail with `license_required`.
- **Edit handoff.** Canva requires a way back into Canva after every
  design action: results get an `edit_url`
  (`https://www.canva.com/design/{id}/edit` when Canva sent none).
- **Inline media.** Image or audio content in a tool result is saved to
  the requested folder or summarized (type and size); its base64 is never
  passed to the agent.
- **Plans.** All plans: generation, editing, search, export, comments,
  uploads. Pro and above: resize, autofill, Brand Kits, brand templates.
  Rate limits are per user across all of their MCP clients (300/min
  default; e.g. `generate-image` 10/min, `generate-design` 20/min).
- **Usage policy.** No background reading of designs, folders or Brand
  Kits (no listener); Brand Kit data stays inside Canva design work; show
  credit, plan and quota errors to the user.

## Live smoke checklist

1. Connect: Settings > Integrations > Canva > Sign in.
2. "Which Canva account is connected?" → `get_canva_account`
3. "Find my latest designs" → `search_canva_designs` (each with edit_url)
4. "Create an Instagram post for our summer sale, 30% off" →
   `create_canva_design` returns the design and its edit link.
5. "Change the headline to Summer Sale and save it" → `start_canva_edit`,
   `edit_canva_design`, `preview_canva_edit`, `save_canva_edit`
6. "Export it as PNG to my Pictures folder" → `get_canva_export_formats`,
   `export_canva_design` with `save_dir`
7. "Generate an image of a lighthouse at dawn" → `generate_canva_image`
8. "Upload C:/.../logo.png to Canva" → `upload_file_to_canva`
