# Cloudflare

Domains, DNS, redirects, firewall, traffic, Workers, websites, R2 files, D1
databases, KV, tunnels and email forwarding.

## Multi-account
- One connected account = one Cloudflare user or API token. Every action
  accepts an optional `account`. Omit it to use the primary account.
- That user may reach several Cloudflare accounts.
  `get_cloudflare_account` lists them; pass `account_id` to work in another
  one than the default.
- To connect a second Cloudflare user with sign-in, the user logs out of
  dash.cloudflare.com in the browser first.

## Essentials
- **Domains by name.** `zone` takes the domain name. A subdomain or URL works
  too.
- **DNS.** `proxied: true` sends web traffic through Cloudflare; use it for
  websites. Mail, SSH and other services need `proxied: false`. Read the
  existing records before adding one: two records of the same name can break
  a site.
- **Site shows an old version.** `refresh_cloudflare_cache` with the exact
  `urls`. Clear everything only when the user asks.
- **Under attack.** `update_cloudflare_zone_setting` with `security_level` =
  `under_attack`, look at `get_cloudflare_security_events`, then block the
  source. Set the level back afterwards.
- **Publishing a website.** `deploy_cloudflare_site` with the folder that
  holds `index.html` (build first). It gives a workers.dev address;
  `add_cloudflare_worker_domain` puts it on the user's domain. Use
  `deploy_cloudflare_pages` only for a Pages project that already exists.
- **Workers.** `deploy_cloudflare_worker` replaces the whole code: read it
  with `get_cloudflare_worker` first when changing an existing one. Its
  bindings, variables and secrets stay. After a deploy, open the address and
  check `get_cloudflare_worker_logs`.
- **D1.** Show the user any SQL that writes or deletes before running it.
- **Public buckets.** `set_cloudflare_bucket_public` lets anyone read every
  file in the bucket. Say so and ask first.
- **Tunnels.** `create_cloudflare_tunnel` returns a command with a secret.
  The user runs it on the machine that has the service, then
  `set_cloudflare_tunnel_route` gives it a hostname.
- **Email forwarding** replaces the domain's MX records when it is turned on.
  If the domain already receives mail elsewhere, warn the user. A new
  destination confirms by email before mail arrives.
- **Permission errors.** Follow the fix in the message: reconnect with Full
  access, or edit the API token. Retrying does not help.
- **Anything else**: `call_cloudflare_api` with a path from
  developers.cloudflare.com/api. Confirm with the user before any call that
  is not a GET.
- **Confirm first** before deleting anything, and before changing DNS or
  security of a live domain.
