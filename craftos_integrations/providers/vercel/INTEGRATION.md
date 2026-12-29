# Vercel: Integration Reference

REST API at `https://api.vercel.com`. Spec: `https://openapi.vercel.sh`. The
client was checked request by request against that spec.

## Essentials

- **Auth.** Bearer access token from vercel.com/account/settings/tokens. It
  can be limited to one team and an end date. "Sign in with Vercel" (OAuth)
  grants identity scopes only, and Vercel's hosted agent server takes
  approved clients only.
- **Identity.** `GET /v2/user` (`id`) plus the team chosen at connect: the
  one typed, else the user's `defaultTeamId`, else the only team.
- **Team on every call.** `teamId` for ids (`team_...`), `slug` for names.
  The registrar endpoints take `teamId` only, so a name is resolved first.
- **Errors.** `{"error": {code, message}}`. `invalidToken: true` means the
  token is dead; a plain 403 is about the team or the user's role.
- **Limits.** 429 carries `x-ratelimit-reset` (epoch seconds) and is retried
  for every method. 5xx is retried for reads only.
- **Folder deployments.** `POST /v13/deployments` with the SHA-1 of each
  file. Vercel answers `missing_files` with the contents it lacks; only those
  go to `POST /v2/files`, and the deployment is created again.
  `skipAutoDetectionConfirmation=1` lets Vercel detect the framework of a new
  project. `.vercelignore` wins over `.gitignore`. `.env` files are left out,
  because a project without a build would serve them publicly.
- **Git deployments** build the source from the project's `link`: `repoId`
  for GitHub, `projectId` for GitLab, `uuid` and `workspaceUuid` for
  Bitbucket.
- **Promote.** The API promotes production builds only. For a preview the
  client creates a production deployment from it, which is a new build.
- **Rollback.** Without a deployment, the newest READY production deployment
  older than the live one.
- **Runtime logs** are an endless stream of JSON lines that starts now. The
  client reads it for a bounded time.
- **Lists** page with `until` = `pagination.next`; projects use `from`.
- **Global Config** is the new name of Edge Config (`/v1/global-config`, ids
  `ecfg_...`).
- **DNS.** The spec requires `name` for TXT and SRV records but does not list
  it among their fields; it must be sent.
- **No listener.** Vercel reports events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Vercel, paste a token.
2. "Which Vercel team am I in, and what projects do I have?" →
   `get_vercel_account`, `list_vercel_projects`
3. "Create a project called smoke-test and deploy this folder as a preview" →
   `create_vercel_project`, `deploy_vercel_folder`, `get_vercel_deployment`
4. "Set API_URL for production and preview, and redeploy" →
   `set_vercel_env`, `redeploy_vercel_deployment`
5. "Why did my last deployment fail?" → `list_vercel_deployments`,
   `get_vercel_build_logs`
6. "Which pages got the most visits this month?" → `get_vercel_traffic`
7. "Is acme-smoke-test.dev free, and what does it cost?" →
   `price_vercel_domain`
8. "Delete the smoke-test project" → `delete_vercel_project`
