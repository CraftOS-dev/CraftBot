# Dropbox: Integration Reference

Dropbox API v2 (files, sharing, file requests, users). Docs:
docs.dropboxapi.com; the route definitions are the `*.stone` files in
github.com/dropbox/dropbox-api-spec.

## Essentials

- **Connect.** PKCE OAuth with an app key only (Dropbox desktop apps are
  public clients; no secret). With CraftBot's app key configured
  (`DROPBOX_SHARED_APP_KEY`, env or embedded) Settings shows one "Sign in
  with Dropbox" button. Without it, the user enters the App key of their own
  Dropbox app and approves in the browser. The app must list the redirect
  URI `http://localhost:8765` exactly (Dropbox has no port wildcards).
- **Tokens.** `token_access_type=offline` gives a 4-hour access token plus a
  refresh token that lasts until revoked. The app key is stored with the
  credential: a refresh must use the key that issued the grant. Calls refresh
  ahead of expiry and once more on a 401. App Console "Generate access token"
  tokens expire in hours, which is why the token path asks for an app key.
- **Adding a second account.** `force_reauthentication=true` signs the
  browser out of Dropbox on the authorize page, so the user can sign in to a
  different account.
- **Scopes.** No `scope` parameter is sent: the grant receives everything
  enabled on the app's Permissions tab. A user's own app needs
  account_info.read and read/write for files.metadata, files.content,
  sharing and file_requests; a missing one makes those actions fail with
  `missing_scope`.
- **Identity.** `account_id` (`dbid:…`, 40 characters), lowercased. Email is
  only the default nickname: Dropbox says email is not stable.
- **Hosts.** RPC on `api.dropboxapi.com` (JSON body; argument-less
  endpoints take the literal body `null`). Uploads and downloads on
  `content.dropboxapi.com` with arguments in the `Dropbox-API-Arg` header,
  ASCII-escaped (`\uXXXX`) because header values must be ASCII; download
  metadata returns in `Dropbox-API-Result`.
- **Uploads.** One request up to 150 MB; larger files go through an upload
  session in 32 MB chunks (sessions last 48 hours, files up to 350 GB).
- **Errors.** 409 carries `error_summary` (e.g. `path/not_found/..`), shown
  as the message, with the structured `error` in `details`. 429 and 5xx are
  retried after `Retry-After`. Lock contention (`too_many_write_operations`)
  arrives as 429 with Retry-After 0 and is retried.
- **Watch folders.** The listener idles until `watch_folders` is set. It
  keeps one recursive cursor over the whole Dropbox and waits on
  `notify.dropboxapi.com/2/files/list_folder/longpoll` (no Authorization
  header, 120 s hold plus up to 90 s jitter, honors `backoff`). A `reset`
  error tag means the cursor expired; a fresh one is taken. The cursor is
  persisted, so changes made while CraftBot was off are reported on start.
- **App status.** A new Dropbox app is in development: up to 500 linked
  users, and once it links 50 it must get production approval within two
  weeks or linking freezes.
