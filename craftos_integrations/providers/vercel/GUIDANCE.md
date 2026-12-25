# Vercel

Deploy sites and apps, follow builds, read logs, manage environment
variables, domains and DNS, roll back, and read traffic.

## Multi-account
- One connected account = one Vercel user in one team. Every action accepts
  an optional `account`. Omit it to use the primary account.
- One connection often reaches several teams. `list_vercel_teams` shows
  them; pass `team` (name or id) to work in another one. "Not found" usually
  means the project is in a different team.

## Essentials
- **Preview first.** Deploys are previews unless `production` is true. When
  the user has not asked to go live, deploy a preview, give them the URL, and
  publish after they agree.
- **A deploy is not done when it is created.** Call `get_vercel_deployment`
  with `wait_seconds` until the state is READY or ERROR. On ERROR the answer
  holds the end of the build log: read it, fix the cause, deploy again.
- **Folder or Git.** For a project connected to a repository, prefer
  `deploy_vercel_branch`: the next push replaces a folder deployment. Use
  `deploy_vercel_folder` for local work and projects without Git.
- **New site.** `create_vercel_project`, then `deploy_vercel_folder`.
- **.env files are never uploaded.** The result lists the ones left out. Set
  their variables with `set_vercel_env`.
- **Variables apply from the next deployment.** After `set_vercel_env`, use
  `redeploy_vercel_deployment`. Use `sensitive` for keys and passwords.
  Never repeat a secret value in your reply.
- **Site is broken after a release.** `rollback_vercel_project` restores the
  previous version at once, without a build. Then look for the cause.
- **Domains.** `add_vercel_project_domain` returns the DNS records to add.
  When the domain uses Vercel DNS you can add them with
  `create_vercel_dns_record`; otherwise the user adds them at their
  registrar. Then `verify_vercel_project_domain`.
- **Buying a domain costs money.** `price_vercel_domain` gives the price; the
  user buys it at vercel.com.
- **Runtime logs are live.** `get_vercel_runtime_logs` watches from now on.
  Ask the user to open the page, or open it yourself, while it watches.
- **Traffic** needs Web Analytics turned on for the project.
- **Confirm first** before anything on the live site, and before deleting a
  project, deployment, domain, variable or DNS record.
