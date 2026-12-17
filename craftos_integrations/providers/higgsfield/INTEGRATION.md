# Higgsfield: Integration Reference

Higgsfield's hosted API at `https://mcp.higgsfield.ai/mcp` (Streamable HTTP,
JSON-RPC 2.0). It acts as the person's own Higgsfield account and bills the
account's plan credits. Higgsfield's developer API (`platform.higgsfield.ai`,
API key and secret) bills a separate prepaid dollar balance that plan
credits cannot fund, so it is not used.

## Essentials

- **Connect.** OAuth 2.0 at `mcp.higgsfield.ai/oauth2` (metadata at
  `/.well-known/oauth-authorization-server`): dynamic client registration
  (`/oauth2/register`, RFC 7591), kept once per install in
  `higgsfield_client.json`. Then PKCE S256 as a public client (no secret),
  scopes `openid email offline_access`, and
  `resource=https://mcp.higgsfield.ai/mcp` on the authorize and token
  requests (RFC 8707). Authorize forwards to Higgsfield's own sign-in
  (`higgsfield.ai/_clerk`). A failed code exchange drops the registration so
  the next attempt registers afresh. The server also offers the device-code
  grant; it is not needed because the loopback redirect is accepted.
- **No account chooser.** Sign-in uses the browser's higgsfield.ai session,
  so a second account needs the user to sign out there first
  (`has_chooser=False`).
- **Tokens.** Access tokens refresh with the refresh token and the
  registered client id (refresh tokens may rotate). Calls refresh ahead of
  expiry and once more on a 401.
- **Identity.** `sub` from the `id_token` (falling back to the access
  token's claims), lowercased. Email or name is the default nickname.
- **Sessions.** `initialize` once per client (`Mcp-Session-Id` header and
  the negotiated `MCP-Protocol-Version` on later requests), then
  `tools/call`. A 404 on a session id reopens it. Responses arrive as JSON
  or as a short SSE stream.
- **No retries on writes.** Reads retry 429 and 5xx after `Retry-After`.
  Generation, upload and other write calls go out once: Higgsfield may have
  accepted and billed a submission whose response was lost, and it asks
  clients not to resubmit after a timeout. A timed-out write says so and
  points the agent at the generation history.
- **Tool list.** About 280 tools, read once per client from `tools/list`.
  Tools with declared properties get exactly those arguments (others are
  dropped and reported as `ignored_arguments`); a failed call returns the
  accepted and required arguments. A tool missing from the list is reported
  as not offered for the account.
- **Generation params.** `generate_image`, `generate_video`,
  `generate_audio`, `generate_3d`, the editing tools (`upscale_image`,
  `upscale_video`, `remove_background`, `outpaint_image`, `reframe`,
  `motion_control`, `voice_change`, `dubbing`) and the `estimate_*_cost`
  tools take one `params` object whose fields depend on the model; its
  schema is not declared in the tool list, and the server validates it
  (errors name the bad field). `models_explore` (`action: get`) gives a
  model's fields and media roles. `model: "auto"` uses Higgsfield's default
  image or video model.
- **Media.** `medias[].value` is a media id or a finished job id, never a
  URL; `role` is one the model declares. Local files: `media_upload`
  (filename, content type) returns a presigned `upload_url` and `media_id`;
  PUT the bytes there, then `media_confirm` with the type (`image`,
  `video`, `audio`, or `file`). Web files: `media_import_url` (50 MB max).
- **Cost.** `estimate_image_cost`, `estimate_video_cost` and
  `estimate_audio_cost` return the credit cost and a `quote_ref`;
  `params: {"ref": quote_ref}` then generates exactly that request. Video
  and audio generation refuse `get_cost`; image, 3D, upscale, outpaint and
  reframe accept `get_cost: true` as a preflight.
- **Jobs.** `job_status` (`jobId`, optional `sync: true` to have the server
  wait up to ~25 s) returns `{id, type, status, model, params, results}`
  and `poll_after_seconds` while running. Images finish in ~10-20 s,
  videos in 1-3 min, Soul training in ~10 min, YouTube clipping in up to
  30+ min. Result files are https URLs inside `results`.
- **Billing errors.** Out of credits, plan or rate limits end with a
  `Recovery:` line naming `show_plans_and_credits`; that tool returns
  checkout links. `confirm_billing_purchase` charges a saved card and is
  widget-only: never call it.
- **TikTok.** Publishing is two steps; `tiktok_publish` needs the
  `publish_token` from the prepare result, which the client keeps per
  `publish_session_id`. Media must be Higgsfield-hosted. Per account: at
  most 5 posts per minute and 13 per 24 hours.
- **Element deletion.** `elements_delete` previews first and executes with
  the preview's `expected_fingerprint`; `delete_higgsfield_element` runs
  both after CraftBot's own destructive-action confirmation.
- **Widget tools.** Many tools also open a UI widget in clients that
  support MCP Apps; they still return their data as text and structured
  content, which is what this client reads.

## Live smoke checklist

1. Connect: Settings > Integrations > Higgsfield > Sign in.
2. "How many Higgsfield credits do I have?" → `get_higgsfield_balance`
3. "Generate an image of a red bicycle on a beach" →
   `generate_higgsfield_image` returns result URLs.
4. "Save it to my Pictures folder" → `download_higgsfield_results`
5. "How much would a 5 second video of a drone over a valley cost?" →
   `estimate_higgsfield_cost`
6. "Upload C:/…/photo.jpg and cut out the background" →
   `upload_file_to_higgsfield`, `cut_out_higgsfield_background`
7. "List my last 5 Higgsfield generations" → `list_higgsfield_generations`
8. "What voices can I use?" → `list_higgsfield_voices`
