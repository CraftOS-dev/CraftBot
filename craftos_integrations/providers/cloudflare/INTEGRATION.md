# Cloudflare: Integration Reference

REST API v4 at `https://api.cloudflare.com/client/v4` (spec:
github.com/cloudflare/api-schemas), reached in one of two ways. The client was
checked request by request against the spec.

## Two ways to connect

- **Cloudflare sign-in** (Use OAuth Instead). Cloudflare has no open OAuth for its
  REST API. Its hosted server at `https://mcp.cloudflare.com/mcp` does:
  dynamic client registration (`/register`, kept once per install in
  `cloudflare_client.json`), PKCE S256, no secret, `resource` on the
  authorize and token requests. Each API request goes through the server's
  `execute` tool as a small fixed program that calls
  `cloudflare.request({method, path, headers, body})` once. Values are JSON
  literals, so no value can become code. `truncate: false` returns the whole
  answer. Source: github.com/cloudflare/mcp.
- **API token.** Straight to the REST API. User tokens are verified at
  `/user/tokens/verify`, account tokens at
  `/accounts/{id}/tokens/verify` (needs the Account ID field).

Both give the same `Reply`; refusals raise `CloudflareError` with the API's
status and body. The tests run the client through both.

## Essentials

- **Permissions at sign-in.** Cloudflare's page preselects read permissions
  at most, whatever a client asks. The user sets Base scopes to Full access
  for changes. CraftBot asks for the reads its actions use, limited to names
  the server still offers, because an unknown one ends the sign-in.
- **No account chooser.** Sign-in uses the browser's Cloudflare session
  (`has_chooser=False`).
- **Identity.** Sign-in: `whoami` (`user:<id>`). Token: `/user` id when
  readable, else the account id, else a fingerprint.
- **Files.** `cloudflare.request` parses JSON, which would change the bytes
  of a JSON file, so downloads and KV reads use `fetch` in the program and
  come back as base64. Uploads over sign-in are limited to 15 MB per request.
- **Errors.** `{"errors": [{code, message, error_chain}]}`. 10000, 9109 and
  403 mean a missing permission; the message says how to add it.
- **Limits.** 1200 requests per five minutes per user. 429 is retried, 5xx
  for reads only. The hosted server paces itself.
- **Rules.** Redirects and firewall rules live in the zone's entrypoint
  ruleset of their phase. A 404 there means no rules yet: the first rule
  creates it with PUT, later ones are added with POST.
- **Redirects** use the `wildcard` operator and `wildcard_replace`, so `*`
  works in the source and `${1}` in the target.
- **Worker uploads.** Multipart with a `metadata` part. `keep_bindings` lists
  the types of the existing bindings and `keep_assets` keeps a site's files.
  Code with `export` is a module, else service worker syntax.
- **Sites** are Workers with static assets: a manifest of path, hash (first
  32 hex characters of SHA-256) and size returns upload groups and a token
  that authorizes only the uploads; the last upload returns the completion
  token for the metadata.
- **Pages** wants BLAKE3 of the base64 content plus the extension as the
  file key. `_blake3.py` implements it (official test vectors in the tests).
- **Analytics** come from the GraphQL API. How far back and how wide a query
  may be depends on the plan; its error says so.
- **No listener.** Cloudflare reports events to public webhooks only.

Known differences from the spec, all documented by Cloudflare: module parts
and asset parts use free field names, R2 keys keep their slashes in the path
(as Wrangler sends them), the last tunnel route has no hostname, and the
entrypoint PUT needs only `rules`.

## Live smoke checklist

1. Connect: Settings, Integrations, Cloudflare, Use OAuth Instead, Full access.
2. "Which domains do I have on Cloudflare?" → `list_cloudflare_zones`
3. "Add a TXT record smoke-test with the value hello, then delete it" →
   `create_cloudflare_dns_record`, `delete_cloudflare_dns_record`
4. "How much traffic did my site get this week?" → `get_cloudflare_traffic`
5. "Publish this folder as a site called smoke-test" →
   `deploy_cloudflare_site`, then `delete_cloudflare_worker`
6. "Create a D1 database called smoke, make a table and read it" →
   `create_cloudflare_database`, `query_cloudflare_database`,
   `delete_cloudflare_database`
7. "Upload this photo to a new bucket" → `create_cloudflare_bucket`,
   `upload_cloudflare_object`
