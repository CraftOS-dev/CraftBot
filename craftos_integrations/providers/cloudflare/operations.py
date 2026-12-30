"""Cloudflare operations: schemas over CloudflareClient.

No operation declares an ``account`` input: the host injects it to choose the
connected user. ``account_id`` is something else: a Cloudflare account that
user can reach.

Left out on purpose, all reachable with ``call_cloudflare_api``:

- Zero Trust (Access, Gateway, devices, DLP), Magic networking, Email
  Security, load balancing, Spectrum, waiting rooms: set up by a team in the
  dashboard.
- Stream, Images, Queues, Workflows, Vectorize, AI Gateway, Hyperdrive,
  Durable Objects, containers: used from inside Workers, not from a chat.
- Registrar purchases, plans and billing: they spend the user's money.
- API tokens and members: account settings a person changes.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op


def _p(kind: str, description: str, example: Any, required: bool = False) -> Dict:
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        item = example[0] if example else ""
        schema["items"] = {"type": "object" if isinstance(item, dict) else "string"}
    return schema


_ZONE = _p("string", "Domain name or zone id.", "acme.dev", True)
_ACCOUNT = {
    "account_id": _p(
        "string",
        "Cloudflare account id. Omit for the default one.",
        "023e105f4ecef8ad9ca31a8372d0c353",
    )
}
_PAGE = _p("integer", "Page number, from 1.", 1)
_CURSOR = _p("string", "next_cursor from the previous page.", "")
_RECORD = _p("string", "Record id, or its full name when unique.", "api.acme.dev", True)
_RULE = _p("string", "Rule id.", "3a03d665bac047339bb530ecb439a90d", True)
_WORKER = _p("string", "Worker name.", "my-api", True)
_PROJECT = _p("string", "Pages project name.", "my-site", True)
_BUCKET = _p("string", "Bucket name.", "photos", True)
_DATABASE = _p("string", "Database name or id.", "orders", True)
_NAMESPACE = _p("string", "Namespace name or id.", "sessions", True)
_KEY = _p("string", "Key.", "user:42", True)
_TUNNEL = _p("string", "Tunnel name or id.", "home-server", True)
_PROXIED = _p(
    "boolean", "true sends web traffic through Cloudflare (A, AAAA, CNAME).", True
)
_TTL = _p("integer", "Seconds; 1 is automatic (default).", 1)
_DATA = _p(
    "object",
    "Fields of SRV, CAA and similar records, in place of content.",
    {"priority": 10, "weight": 5, "port": 5060, "target": "sip.acme.dev"},
)
_HOURS = _p("number", "Hours back from now (default 24).", 24)
_LOCATION = _p("string", "wnam, enam, weur, eeur, apac or oc.", "weur")

ZONES = "cloudflare_zones"
DNS = "cloudflare_dns"
REDIRECTS = "cloudflare_redirects"
SECURITY = "cloudflare_security"
ANALYTICS = "cloudflare_analytics"
WORKERS = "cloudflare_workers"
PAGES = "cloudflare_pages"
R2 = "cloudflare_r2"
D1 = "cloudflare_d1"
KV = "cloudflare_kv"
TUNNELS = "cloudflare_tunnels"
EMAIL = "cloudflare_email"
ACCOUNT = "cloudflare_account"
MAIN = "cloudflare"


def _zones() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_zones",
            "list_zones",
            description="List or search the user's domains with status and plan.",
            tags=(ZONES, MAIN),
            input_schema={
                "search": _p("string", "Part of the domain name.", "acme"),
                "status": _p("string", "active, pending or moved.", "active"),
                "page": _PAGE,
                "per_page": _p("integer", "Results per page (max 50).", 50),
            },
        ),
        client_op(
            "get_cloudflare_zone",
            "get_zone",
            description="Get a domain: status, plan and nameservers.",
            tags=(ZONES, MAIN),
            input_schema={"zone": _ZONE},
        ),
        client_op(
            "add_cloudflare_zone",
            "add_zone",
            description=(
                "Add a domain the user owns to Cloudflare. Returns the nameservers "
                "to set at the registrar."
            ),
            tags=(ZONES,),
            parallelizable=False,
            input_schema={
                "domain": _p("string", "Domain name.", "acme.dev", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_zone",
            "delete_zone",
            description=(
                "Remove a domain from Cloudflare with its DNS records and settings, "
                "permanently. Its sites and email stop working."
            ),
            tags=(ZONES,),
            parallelizable=False,
            destructive=True,
            input_schema={"zone": _ZONE},
        ),
        client_op(
            "get_cloudflare_zone_settings",
            "get_zone_settings",
            description=(
                "Read a domain's settings: SSL mode, HTTPS, security level, caching, "
                "development mode and more."
            ),
            tags=(ZONES, MAIN),
            input_schema={
                "zone": _ZONE,
                "settings": _p(
                    "array", "Setting ids. Omit for the common ones.", ["ssl"]
                ),
            },
        ),
        client_op(
            "update_cloudflare_zone_setting",
            "update_zone_setting",
            description=(
                "Change one setting of a domain. For an attack, set security_level "
                "to under_attack; to see edits at once, development_mode to on."
            ),
            tags=(ZONES, MAIN),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "setting": _p(
                    "string",
                    "ssl (off, flexible, full, strict), always_use_https (on, off), "
                    "security_level (off, low, medium, high, under_attack), "
                    "development_mode, min_tls_version, browser_cache_ttl...",
                    "security_level",
                    True,
                ),
                "value": _p("string", "New value.", "under_attack", True),
            },
        ),
        client_op(
            "refresh_cloudflare_cache",
            "purge_cache",
            description=(
                "Clear cached files so visitors get the new version. Give one of "
                "urls, prefixes, hosts, tags or everything."
            ),
            tags=(ZONES, MAIN),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "urls": _p("array", "Full URLs.", ["https://acme.dev/logo.png"]),
                "prefixes": _p("array", "URL starts.", ["acme.dev/blog"]),
                "hosts": _p("array", "Hostnames.", ["www.acme.dev"]),
                "tags": _p("array", "Cache tags.", ["products"]),
                "everything": _p("boolean", "Clear the whole domain.", False),
            },
        ),
    ]


def _dns() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_dns_records",
            "list_dns_records",
            description="List or search the DNS records of a domain.",
            tags=(DNS, MAIN),
            input_schema={
                "zone": _ZONE,
                "type": _p("string", "A, AAAA, CNAME, MX, TXT...", "CNAME"),
                "name": _p("string", "Exact full name.", "www.acme.dev"),
                "search": _p("string", "Part of any field.", "mail"),
                "page": _PAGE,
                "per_page": _p("integer", "Results per page (max 1000).", 100),
            },
        ),
        client_op(
            "create_cloudflare_dns_record",
            "create_dns_record",
            description="Add a DNS record to a domain.",
            tags=(DNS, MAIN),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "type": _p("string", "A, AAAA, CNAME, MX, TXT, SRV, CAA...", "A", True),
                "name": _p(
                    "string", "Full name, or @ for the root.", "api.acme.dev", True
                ),
                "content": _p("string", "Address, target or text.", "192.0.2.10"),
                "proxied": _PROXIED,
                "ttl": _TTL,
                "priority": _p("integer", "For MX (default 10).", 10),
                "data": _DATA,
                "comment": _p("string", "What it is for.", "API server"),
            },
        ),
        client_op(
            "update_cloudflare_dns_record",
            "update_dns_record",
            description="Change a DNS record. Only the given fields change.",
            tags=(DNS, MAIN),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "record": _RECORD,
                "content": _p("string", "New address, target or text.", "192.0.2.11"),
                "name": _p("string", "New full name.", "api2.acme.dev"),
                "proxied": _PROXIED,
                "ttl": _TTL,
                "priority": _p("integer", "For MX.", 10),
                "data": _DATA,
                "comment": _p("string", "New comment.", ""),
            },
        ),
        client_op(
            "delete_cloudflare_dns_record",
            "delete_dns_record",
            description="Delete a DNS record permanently.",
            tags=(DNS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"zone": _ZONE, "record": _RECORD},
        ),
        client_op(
            "export_cloudflare_dns",
            "export_dns",
            description="Export a domain's DNS records as a zone file, as a backup.",
            tags=(DNS,),
            local_paths=("save_to",),
            input_schema={
                "zone": _ZONE,
                "save_to": _p(
                    "string",
                    "File to write. Omit to get the text.",
                    "C:/Users/me/acme.txt",
                ),
            },
        ),
        client_op(
            "import_cloudflare_dns",
            "import_dns",
            description="Add the DNS records of a zone file (BIND format) to a domain.",
            tags=(DNS,),
            parallelizable=False,
            local_paths=("file_path",),
            input_schema={
                "zone": _ZONE,
                "file_path": _p("string", "Zone file.", "C:/Users/me/acme.txt", True),
                "proxied": _PROXIED,
            },
        ),
    ]


def _rules() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_redirects",
            "list_redirects",
            description="List the redirect rules of a domain.",
            tags=(REDIRECTS,),
            input_schema={"zone": _ZONE},
        ),
        client_op(
            "create_cloudflare_redirect",
            "create_redirect",
            description=(
                "Redirect a URL to another. * in from_url matches anything and is "
                "${1}, ${2} in to_url."
            ),
            tags=(REDIRECTS,),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "from_url": _p("string", "Address to catch.", "acme.dev/blog/*", True),
                "to_url": _p(
                    "string",
                    "Where to send visitors.",
                    "https://blog.acme.dev/${1}",
                    True,
                ),
                "status": _p(
                    "integer", "301 (permanent, default), 302, 307 or 308.", 301
                ),
                "keep_query": _p("boolean", "Keep ?query (default true).", True),
                "name": _p("string", "Name of the rule.", "Blog moved"),
            },
        ),
        client_op(
            "delete_cloudflare_redirect",
            "delete_redirect",
            description="Delete a redirect rule.",
            tags=(REDIRECTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"zone": _ZONE, "rule_id": _RULE},
        ),
        client_op(
            "list_cloudflare_firewall_rules",
            "list_firewall_rules",
            description="List a domain's custom firewall rules.",
            tags=(SECURITY,),
            input_schema={"zone": _ZONE},
        ),
        client_op(
            "create_cloudflare_firewall_rule",
            "create_firewall_rule",
            description="Block or challenge requests that match an expression.",
            tags=(SECURITY,),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "name": _p("string", "Name of the rule.", "Protect login", True),
                "expression": _p(
                    "string",
                    "In Cloudflare's rules language.",
                    'http.request.uri.path eq "/login" and ip.src.country ne "JP"',
                    True,
                ),
                "action": _p(
                    "string",
                    "managed_challenge (default), block, js_challenge or log.",
                    "managed_challenge",
                ),
            },
        ),
        client_op(
            "delete_cloudflare_firewall_rule",
            "delete_firewall_rule",
            description="Delete a custom firewall rule.",
            tags=(SECURITY,),
            parallelizable=False,
            destructive=True,
            input_schema={"zone": _ZONE, "rule_id": _RULE},
        ),
        client_op(
            "list_cloudflare_ip_rules",
            "list_ip_rules",
            description="List blocked, challenged and allowed addresses and countries.",
            tags=(SECURITY,),
            input_schema={
                "zone": _ZONE,
                "page": _PAGE,
                "per_page": _p("integer", "Results per page (max 1000).", 50),
            },
        ),
        client_op(
            "create_cloudflare_ip_rule",
            "create_ip_rule",
            description="Block, challenge or allow an address, range, network or country.",
            tags=(SECURITY,),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "value": _p(
                    "string",
                    "IP address, range, AS number or two-letter country.",
                    "203.0.113.7",
                    True,
                ),
                "action": _p(
                    "string", "block (default), managed_challenge or allow.", "block"
                ),
                "notes": _p("string", "Why.", "Login attempts"),
            },
        ),
        client_op(
            "delete_cloudflare_ip_rule",
            "delete_ip_rule",
            description="Delete the rule for an address, range, network or country.",
            tags=(SECURITY,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "zone": _ZONE,
                "rule": _p("string", "Rule id, or the address.", "203.0.113.7", True),
            },
        ),
    ]


def _analytics() -> List[Operation]:
    return [
        client_op(
            "get_cloudflare_traffic",
            "get_traffic",
            description=(
                "Get requests, visitors, page views, data and threats of a domain, "
                "per day."
            ),
            tags=(ANALYTICS, MAIN),
            input_schema={
                "zone": _ZONE,
                "days": _p("integer", "Days back, today included (default 7).", 7),
            },
        ),
        client_op(
            "get_cloudflare_top_traffic",
            "get_top_traffic",
            description="Get the top pages, countries, status codes or referrers.",
            tags=(ANALYTICS,),
            input_schema={
                "zone": _ZONE,
                "by": _p(
                    "string",
                    "path (default), country, status, host, referrer, device, "
                    "browser, cache or ip.",
                    "path",
                ),
                "hours": _HOURS,
                "limit": _p("integer", "Rows (default 10, max 100).", 10),
            },
        ),
        client_op(
            "get_cloudflare_security_events",
            "get_security_events",
            description="List what Cloudflare blocked or challenged recently.",
            tags=(ANALYTICS,),
            input_schema={
                "zone": _ZONE,
                "hours": _HOURS,
                "limit": _p("integer", "Events (default 50, max 1000).", 50),
            },
        ),
        client_op(
            "query_cloudflare_analytics",
            "query_analytics",
            description="Run any query on Cloudflare's GraphQL Analytics API.",
            tags=(ANALYTICS,),
            input_schema={
                "query": _p(
                    "string", "GraphQL query.", "{ viewer { __typename } }", True
                ),
                "variables": _p("object", "Query variables.", {"zone": "023e105f"}),
            },
        ),
    ]


def _workers() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_workers",
            "list_workers",
            description="List Workers and Worker sites.",
            tags=(WORKERS, MAIN),
            input_schema={**_ACCOUNT},
        ),
        client_op(
            "get_cloudflare_worker",
            "get_worker",
            description="Get a Worker: addresses, bindings, schedules and code.",
            tags=(WORKERS, MAIN),
            input_schema={
                "name": _WORKER,
                "include_code": _p("boolean", "Return the code (default true).", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "deploy_cloudflare_worker",
            "deploy_worker",
            description=(
                "Create a Worker or replace its code, and get its address. Existing "
                "bindings, variables and secrets stay."
            ),
            tags=(WORKERS, MAIN),
            parallelizable=False,
            local_paths=("file_path",),
            input_schema={
                "name": _WORKER,
                "code": _p(
                    "string",
                    "JavaScript module. Give this or file_path.",
                    "export default { async fetch() { return new Response('Hi') } }",
                ),
                "file_path": _p(
                    "string", "One bundled .js file.", "C:/Users/me/worker.js"
                ),
                "variables": _p("object", "Plain variables.", {"MODE": "live"}),
                "bindings": _p(
                    "array",
                    "Bindings, as the Workers API names them.",
                    [{"type": "kv_namespace", "name": "CACHE", "namespace_id": "0f2a"}],
                ),
                "compatibility_date": _p("string", "Omit to keep it.", "2026-12-01"),
                "compatibility_flags": _p("array", "Flags.", ["nodejs_compat"]),
                **_ACCOUNT,
            },
        ),
        client_op(
            "deploy_cloudflare_site",
            "deploy_site",
            description=(
                "Publish a folder with a built website and get its address. The "
                "recommended way to host a new site on Cloudflare."
            ),
            tags=(WORKERS, MAIN),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "folder": _p(
                    "string",
                    "Build output with index.html.",
                    "C:/Users/me/my-site/dist",
                    True,
                ),
                "name": _p("string", "Site name.", "my-site", True),
                "single_page_app": _p(
                    "boolean", "Serve index.html for unknown paths.", False
                ),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_worker",
            "delete_worker",
            description="Delete a Worker or Worker site permanently.",
            tags=(WORKERS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"name": _WORKER, **_ACCOUNT},
        ),
        client_op(
            "set_cloudflare_worker_secret",
            "set_worker_secret",
            description="Set a secret of a Worker. Its value cannot be read back.",
            tags=(WORKERS,),
            parallelizable=False,
            input_schema={
                "name": _WORKER,
                "secret": _p("string", "Secret name.", "API_KEY", True),
                "value": _p("string", "Secret value.", "k-123", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_worker_secret",
            "delete_worker_secret",
            description="Delete a secret of a Worker.",
            tags=(WORKERS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "name": _WORKER,
                "secret": _p("string", "Secret name.", "API_KEY", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "set_cloudflare_worker_schedule",
            "set_worker_schedule",
            description="Run a Worker on a schedule. Replaces its schedules.",
            tags=(WORKERS,),
            parallelizable=False,
            input_schema={
                "name": _WORKER,
                "crons": _p(
                    "array",
                    "Cron expressions in UTC. An empty list stops it.",
                    ["0 9 * * *"],
                    True,
                ),
                **_ACCOUNT,
            },
        ),
        client_op(
            "get_cloudflare_worker_logs",
            "get_worker_logs",
            description="Read recent requests, console output and errors of a Worker.",
            tags=(WORKERS,),
            input_schema={
                "name": _WORKER,
                "minutes": _p("integer", "Minutes back (default 60).", 60),
                "errors_only": _p("boolean", "Only errors.", False),
                "search": _p("string", "Text in the message.", "timeout"),
                "limit": _p("integer", "Lines (default 50, max 100).", 50),
                **_ACCOUNT,
            },
        ),
        client_op(
            "add_cloudflare_worker_domain",
            "add_worker_domain",
            description=(
                "Serve a Worker or Worker site on the user's own domain. The DNS "
                "record is made for you."
            ),
            tags=(WORKERS,),
            parallelizable=False,
            input_schema={
                "name": _WORKER,
                "hostname": _p("string", "Domain or subdomain.", "www.acme.dev", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "remove_cloudflare_worker_domain",
            "remove_worker_domain",
            description="Stop serving a Worker on a domain.",
            tags=(WORKERS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "hostname": _p("string", "Domain or subdomain.", "www.acme.dev", True),
                **_ACCOUNT,
            },
        ),
    ]


def _pages() -> List[Operation]:
    deployment = _p(
        "string", "Deployment id.", "f64788e9-fccd-4d4a-a28a-cb84f88f6", True
    )
    return [
        client_op(
            "list_cloudflare_pages",
            "list_pages",
            description="List Pages projects with their domains and latest version.",
            tags=(PAGES, MAIN),
            input_schema={"page": _PAGE, **_ACCOUNT},
        ),
        client_op(
            "deploy_cloudflare_pages",
            "deploy_pages",
            description=(
                "Publish a folder with a built website to a Pages project. For a new "
                "site prefer deploy_cloudflare_site."
            ),
            tags=(PAGES, MAIN),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "folder": _p(
                    "string", "Build output.", "C:/Users/me/my-site/dist", True
                ),
                "project": _PROJECT,
                "branch": _p(
                    "string", "A branch name makes a preview. Omit to go live.", "draft"
                ),
                "create": _p("boolean", "Make the project if it is missing.", False),
                **_ACCOUNT,
            },
        ),
        client_op(
            "list_cloudflare_pages_deployments",
            "list_pages_deployments",
            description="List the versions of a Pages project and their status.",
            tags=(PAGES,),
            input_schema={
                "project": _PROJECT,
                "environment": _p("string", "production or preview.", "production"),
                "page": _PAGE,
                **_ACCOUNT,
            },
        ),
        client_op(
            "get_cloudflare_pages_logs",
            "get_pages_logs",
            description="Read the build log of a Pages version.",
            tags=(PAGES,),
            input_schema={
                "project": _PROJECT,
                "deployment_id": deployment,
                "lines": _p("integer", "Lines from the end (default 100).", 100),
                **_ACCOUNT,
            },
        ),
        client_op(
            "rollback_cloudflare_pages",
            "rollback_pages",
            description="Put an earlier production version of a Pages site live again.",
            tags=(PAGES,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "deployment_id": deployment,
                **_ACCOUNT,
            },
        ),
        client_op(
            "add_cloudflare_pages_domain",
            "add_pages_domain",
            description="Serve a Pages project on the user's own domain.",
            tags=(PAGES,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "hostname": _p("string", "Domain or subdomain.", "www.acme.dev", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_pages_project",
            "delete_pages_project",
            description="Delete a Pages project and its versions permanently.",
            tags=(PAGES,),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, **_ACCOUNT},
        ),
    ]


def _r2() -> List[Operation]:
    key = _p("string", "File key.", "2026/cover.png", True)
    return [
        client_op(
            "list_cloudflare_buckets",
            "list_buckets",
            description="List R2 storage buckets.",
            tags=(R2, MAIN),
            input_schema={
                "search": _p("string", "Part of the name.", "photo"),
                "cursor": _CURSOR,
                **_ACCOUNT,
            },
        ),
        client_op(
            "create_cloudflare_bucket",
            "create_bucket",
            description="Create an R2 storage bucket.",
            tags=(R2,),
            parallelizable=False,
            input_schema={
                "name": _p(
                    "string", "Lowercase letters, digits, dashes.", "photos", True
                ),
                "location": _LOCATION,
                **_ACCOUNT,
            },
        ),
        client_op(
            "set_cloudflare_bucket_public",
            "set_bucket_public",
            description=(
                "Open a bucket to everyone on a public r2.dev address, or close it."
            ),
            tags=(R2,),
            parallelizable=False,
            input_schema={
                "bucket": _BUCKET,
                "public": _p("boolean", "true opens it.", True, True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_bucket",
            "delete_bucket",
            description="Delete an empty R2 bucket permanently.",
            tags=(R2,),
            parallelizable=False,
            destructive=True,
            input_schema={"bucket": _BUCKET, **_ACCOUNT},
        ),
        client_op(
            "list_cloudflare_objects",
            "list_objects",
            description="List the files in an R2 bucket.",
            tags=(R2, MAIN),
            input_schema={
                "bucket": _BUCKET,
                "prefix": _p("string", "Start of the key.", "2026/"),
                "folders": _p("boolean", "Group by folder.", False),
                "cursor": _CURSOR,
                "limit": _p("integer", "Files (default 100, max 1000).", 100),
                **_ACCOUNT,
            },
        ),
        client_op(
            "upload_cloudflare_object",
            "upload_object",
            description="Upload a local file to an R2 bucket. Replaces the same key.",
            tags=(R2,),
            parallelizable=False,
            local_paths=("file_path",),
            input_schema={
                "bucket": _BUCKET,
                "file_path": _p("string", "Local file.", "C:/Users/me/cover.png", True),
                "key": _p("string", "Key. Omit for the file name.", "2026/cover.png"),
                **_ACCOUNT,
            },
        ),
        client_op(
            "download_cloudflare_object",
            "download_object",
            description="Save a file from an R2 bucket.",
            tags=(R2,),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "bucket": _BUCKET,
                "key": key,
                "save_dir": _p("string", "Folder.", "C:/Users/me/Downloads", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_object",
            "delete_object",
            description="Delete a file from an R2 bucket permanently.",
            tags=(R2,),
            parallelizable=False,
            destructive=True,
            input_schema={"bucket": _BUCKET, "key": key, **_ACCOUNT},
        ),
    ]


def _d1() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_databases",
            "list_databases",
            description="List D1 databases with size and number of tables.",
            tags=(D1,),
            input_schema={
                "search": _p("string", "Part of the name.", "ord"),
                "page": _PAGE,
                **_ACCOUNT,
            },
        ),
        client_op(
            "create_cloudflare_database",
            "create_database",
            description="Create a D1 (SQLite) database.",
            tags=(D1,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "orders", True),
                "location": _LOCATION,
                **_ACCOUNT,
            },
        ),
        client_op(
            "query_cloudflare_database",
            "query_database",
            description=(
                "Run SQL on a D1 database. Reads and writes: show the user any "
                "statement that changes data before running it."
            ),
            tags=(D1, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "database": _DATABASE,
                "sql": _p(
                    "string", "SQLite SQL.", "SELECT * FROM orders WHERE id = ?", True
                ),
                "params": _p("array", "Values for the ? marks.", ["42"]),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_database",
            "delete_database",
            description="Delete a D1 database and its data permanently.",
            tags=(D1,),
            parallelizable=False,
            destructive=True,
            input_schema={"database": _DATABASE, **_ACCOUNT},
        ),
    ]


def _kv() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_kv_namespaces",
            "list_namespaces",
            description="List Workers KV namespaces.",
            tags=(KV,),
            input_schema={"page": _PAGE, **_ACCOUNT},
        ),
        client_op(
            "create_cloudflare_kv_namespace",
            "create_namespace",
            description="Create a Workers KV namespace.",
            tags=(KV,),
            parallelizable=False,
            input_schema={"name": _p("string", "Name.", "sessions", True), **_ACCOUNT},
        ),
        client_op(
            "delete_cloudflare_kv_namespace",
            "delete_namespace",
            description="Delete a KV namespace and all its keys permanently.",
            tags=(KV,),
            parallelizable=False,
            destructive=True,
            input_schema={"namespace": _NAMESPACE, **_ACCOUNT},
        ),
        client_op(
            "list_cloudflare_kv_keys",
            "list_keys",
            description="List the keys of a KV namespace.",
            tags=(KV,),
            input_schema={
                "namespace": _NAMESPACE,
                "prefix": _p("string", "Start of the key.", "user:"),
                "cursor": _CURSOR,
                "limit": _p("integer", "Keys (10 to 1000).", 100),
                **_ACCOUNT,
            },
        ),
        client_op(
            "get_cloudflare_kv_value",
            "get_value",
            description="Read the value of a KV key, or save it as a file.",
            tags=(KV,),
            local_paths=("save_dir",),
            input_schema={
                "namespace": _NAMESPACE,
                "key": _KEY,
                "save_dir": _p("string", "Folder to save it in.", ""),
                **_ACCOUNT,
            },
        ),
        client_op(
            "set_cloudflare_kv_value",
            "set_value",
            description="Write a KV key. Replaces its value.",
            tags=(KV,),
            parallelizable=False,
            input_schema={
                "namespace": _NAMESPACE,
                "key": _KEY,
                "value": _p("string", "Text or JSON.", '{"plan": "pro"}', True),
                "expires_in_seconds": _p("integer", "Delete it later (min 60).", 3600),
                **_ACCOUNT,
            },
        ),
        client_op(
            "delete_cloudflare_kv_value",
            "delete_value",
            description="Delete a KV key permanently.",
            tags=(KV,),
            parallelizable=False,
            destructive=True,
            input_schema={"namespace": _NAMESPACE, "key": _KEY, **_ACCOUNT},
        ),
    ]


def _tunnels() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_tunnels",
            "list_tunnels",
            description="List tunnels and whether they are connected.",
            tags=(TUNNELS,),
            input_schema={"page": _PAGE, **_ACCOUNT},
        ),
        client_op(
            "create_cloudflare_tunnel",
            "create_tunnel",
            description=(
                "Create a tunnel, which puts a local service online without opening "
                "ports. Returns the command that starts it."
            ),
            tags=(TUNNELS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "home-server", True),
                **_ACCOUNT,
            },
        ),
        client_op(
            "set_cloudflare_tunnel_route",
            "set_tunnel_route",
            description=(
                "Serve a local address on a hostname through a tunnel, with its DNS "
                "record."
            ),
            tags=(TUNNELS,),
            parallelizable=False,
            input_schema={
                "tunnel": _TUNNEL,
                "hostname": _p("string", "Public hostname.", "home.acme.dev", True),
                "service": _p(
                    "string", "Local address.", "http://localhost:3000", True
                ),
                **_ACCOUNT,
            },
        ),
        client_op(
            "get_cloudflare_tunnel_command",
            "get_tunnel_command",
            description=(
                "Get the command that runs a tunnel. It holds a secret: whoever has "
                "it can run the tunnel."
            ),
            tags=(TUNNELS,),
            input_schema={"tunnel": _TUNNEL, **_ACCOUNT},
        ),
        client_op(
            "delete_cloudflare_tunnel",
            "delete_tunnel",
            description="Delete a tunnel permanently. Stop its connector first.",
            tags=(TUNNELS,),
            parallelizable=False,
            destructive=True,
            input_schema={"tunnel": _TUNNEL, **_ACCOUNT},
        ),
    ]


def _email() -> List[Operation]:
    return [
        client_op(
            "list_cloudflare_email_rules",
            "list_email_rules",
            description=(
                "List a domain's email forwarding rules, whether forwarding is on, "
                "and the confirmed destinations."
            ),
            tags=(EMAIL,),
            input_schema={"zone": _ZONE, **_ACCOUNT},
        ),
        client_op(
            "create_cloudflare_email_rule",
            "create_email_rule",
            description="Forward an address of the domain to another mailbox.",
            tags=(EMAIL,),
            parallelizable=False,
            input_schema={
                "zone": _ZONE,
                "address": _p(
                    "string", "Address on the domain.", "hello@acme.dev", True
                ),
                "forward_to": _p(
                    "string", "Confirmed destination.", "ada@example.org", True
                ),
                "turn_on": _p(
                    "boolean",
                    "Turn email routing on when it is off. Replaces the domain's MX "
                    "records.",
                    False,
                ),
            },
        ),
        client_op(
            "delete_cloudflare_email_rule",
            "delete_email_rule",
            description="Delete an email forwarding rule.",
            tags=(EMAIL,),
            parallelizable=False,
            destructive=True,
            input_schema={"zone": _ZONE, "rule_id": _RULE},
        ),
        client_op(
            "add_cloudflare_email_destination",
            "add_email_destination",
            description="Add a mailbox to forward to. Its owner confirms by email.",
            tags=(EMAIL,),
            parallelizable=False,
            input_schema={
                "email": _p("string", "Mailbox.", "ada@example.org", True),
                **_ACCOUNT,
            },
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_cloudflare_account",
            "get_account",
            description="Get the connected user and the accounts they can reach.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_cloudflare_activity",
            "list_activity",
            description="List who changed what in the account.",
            tags=(ACCOUNT,),
            input_schema={
                "since": _p("string", "Start date (UTC).", "2026-12-20", True),
                "until": _p("string", "End date (UTC).", "2026-12-25", True),
                "actor_email": _p("string", "Only this person.", "ada@example.org"),
                "limit": _p("integer", "Results (default 50, max 1000).", 50),
                "cursor": _CURSOR,
                **_ACCOUNT,
            },
        ),
        client_op(
            "call_cloudflare_api",
            "call_api",
            description=(
                "Call any other Cloudflare API endpoint. Confirm with the user "
                "before anything that is not a GET."
            ),
            tags=(ACCOUNT, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "method": _p("string", "GET, POST, PUT, PATCH or DELETE.", "GET", True),
                "path": _p(
                    "string",
                    "Path after /client/v4. {account_id} is filled in.",
                    "/accounts/{account_id}/queues",
                    True,
                ),
                "query": _p("object", "Query parameters.", {"page": 1}),
                "body": _p("object", "JSON body.", {}),
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_zones(),
        *_dns(),
        *_rules(),
        *_analytics(),
        *_workers(),
        *_pages(),
        *_r2(),
        *_d1(),
        *_kv(),
        *_tunnels(),
        *_email(),
        *_account(),
    ]
