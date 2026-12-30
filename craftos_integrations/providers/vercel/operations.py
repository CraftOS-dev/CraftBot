"""Vercel operations: schemas over VercelClient.

No operation declares an ``account`` input: the host injects it. Every one
takes an optional ``team``, since one token often reaches several.

Left out on purpose:

- Buying, renewing and transferring domains, plan and billing changes: they
  spend the user's money. The price check is here; the purchase is the
  user's, at vercel.com.
- Creating access tokens and team or member administration: account
  settings a person changes.
- Marketplace installations, Secure Compute, sandboxes, drives, container
  registry, AI Gateway, Vercel CI, feature flags, rolling releases, checks
  and drains: products with their own workflows.
- Turning Web Analytics on: Vercel does not document the call for team
  projects. The user turns it on in the project's Analytics tab.
- Firewall rule authoring: custom WAF rules are written and tested in the
  dashboard. Attack mode and IP rules cover the urgent cases.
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
        schema["items"] = {"type": "string"}
    return schema


_TEAM = {"team": _p("string", "Team name or id. Omit for the default team.", "acme")}
_PROJECT = _p("string", "Project name or id.", "my-site", True)
_DEPLOYMENT = _p(
    "string",
    "Deployment id or URL.",
    "dpl_5WJWYSyB7BpgTj3EuwF37WMRBXBtPQ2iTMJHJBJyRfd",
    True,
)
_LIMIT = _p("integer", "Results to return (default 20, max 100).", 20)
_PAGE = _p("integer", "next from the previous page.", 1766620800000)
_DOMAIN = _p("string", "Domain name.", "acme.dev", True)
_ENVIRONMENTS = _p(
    "array",
    "production, preview, development. Default: production and preview.",
    ["production", "preview"],
)
_VARIABLES = _p(
    "object", "Names and values.", {"API_URL": "https://api.acme.dev"}, True
)
_VARIABLE = _p("string", "Variable name or id.", "API_URL", True)
_SENSITIVE = _p(
    "boolean", "Store as sensitive: nobody can read the value again.", False
)
_CONFIG = _p("string", "Config id.", "ecfg_xj2zqkq5yzjvkbqzr1c1p5xkzq", True)
_BUILD = {
    "framework": _p(
        "string", "nextjs, vite, astro, sveltekit... Omit to detect it.", "nextjs"
    ),
    "build_command": _p("string", "Build command.", "npm run build"),
    "install_command": _p("string", "Install command.", "npm install"),
    "output_directory": _p("string", "Folder with the built site.", "dist"),
    "root_directory": _p("string", "Folder of the app in the repository.", "apps/web"),
}
_WINDOW = {
    "since": _p("string", "Start date (included).", "2026-12-01", True),
    "until": _p("string", "End date (included).", "2026-12-25", True),
}
_FILTER = _p(
    "string",
    "OData filter over the same dimensions.",
    "country eq 'JP' and deviceType eq 'mobile'",
)

PROJECTS = "vercel_projects"
DEPLOYMENTS = "vercel_deployments"
ENV = "vercel_env"
DOMAINS = "vercel_domains"
ALIASES = "vercel_aliases"
FIREWALL = "vercel_firewall"
ANALYTICS = "vercel_analytics"
CONFIG = "vercel_config"
WEBHOOKS = "vercel_webhooks"
ACCOUNT = "vercel_account"
MAIN = "vercel"


def _projects() -> List[Operation]:
    return [
        client_op(
            "list_vercel_projects",
            "list_projects",
            description="List or search projects with their framework and live domains.",
            tags=(PROJECTS, MAIN),
            input_schema={
                "search": _p("string", "Part of the project name.", "site"),
                "repository_url": _p(
                    "string", "Only this repository.", "https://github.com/acme/site"
                ),
                "limit": _LIMIT,
                "page": _p("string", "next from the previous page.", ""),
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_project",
            "get_project",
            description=(
                "Get a project: repository, build settings, protection and the "
                "deployment that is live."
            ),
            tags=(PROJECTS, MAIN),
            input_schema={"project": _PROJECT, **_TEAM},
        ),
        client_op(
            "create_vercel_project",
            "create_project",
            description=(
                "Create a project, connected to a Git repository or empty for "
                "folder deployments."
            ),
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p(
                    "string", "Lowercase letters, digits and dashes.", "my-site", True
                ),
                "repository": _p(
                    "string", "owner/repo to deploy on every push.", "acme/site"
                ),
                "repository_host": _p(
                    "string", "github (default), gitlab or bitbucket.", "github"
                ),
                **_BUILD,
                **_TEAM,
            },
        ),
        client_op(
            "update_vercel_project",
            "update_project",
            description="Rename a project or change its build settings.",
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "name": _p("string", "New name.", "my-site-2"),
                "node_version": _p("string", "24.x, 22.x or 20.x.", "24.x"),
                **_BUILD,
                "settings": _p(
                    "object",
                    "Any other project fields, as the Vercel API names them.",
                    {"previewDeploymentsDisabled": True},
                ),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_project",
            "delete_project",
            description=(
                "Delete a project with all its deployments and variables "
                "permanently. Its sites go offline."
            ),
            tags=(PROJECTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, **_TEAM},
        ),
        client_op(
            "set_vercel_project_paused",
            "set_project_paused",
            description="Take a project's live site offline, or bring it back.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "paused": _p("boolean", "true pauses, false resumes.", True, True),
                **_TEAM,
            },
        ),
        client_op(
            "refresh_vercel_cache",
            "purge_cache",
            description="Refresh cached pages and data by cache tag.",
            tags=(PROJECTS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "tags": _p("array", "Cache tags (max 16).", ["products"], True),
                "environment": _p(
                    "string", "production or preview. Omit for both.", "production"
                ),
                **_TEAM,
            },
        ),
    ]


def _deployments() -> List[Operation]:
    return [
        client_op(
            "list_vercel_deployments",
            "list_deployments",
            description="List deployments, newest first, with state, branch and commit.",
            tags=(DEPLOYMENTS, MAIN),
            input_schema={
                "project": _p("string", "Project name or id.", "my-site"),
                "environment": _p("string", "production or preview.", "production"),
                "state": _p(
                    "string", "READY, ERROR, BUILDING, QUEUED or CANCELED.", "ERROR"
                ),
                "branch": _p("string", "Git branch.", "main"),
                "commit": _p(
                    "string",
                    "Full commit SHA.",
                    "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
                ),
                "limit": _LIMIT,
                "page": _PAGE,
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_deployment",
            "get_deployment",
            description=(
                "Get a deployment, or wait for its build to finish. A failed one "
                "comes with the end of its build log."
            ),
            tags=(DEPLOYMENTS, MAIN),
            input_schema={
                "deployment": _DEPLOYMENT,
                "wait_seconds": _p(
                    "integer", "Wait up to this long for the build (max 900).", 300
                ),
                **_TEAM,
            },
        ),
        client_op(
            "deploy_vercel_folder",
            "deploy_folder",
            description=(
                "Deploy a local folder to a project: a preview, or the live site "
                "when production is true. Returns the URL; follow the build with "
                "get_vercel_deployment."
            ),
            tags=(DEPLOYMENTS, MAIN),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "folder": _p(
                    "string", "Folder with the project.", "C:/Users/me/my-site", True
                ),
                "project": _PROJECT,
                "production": _p("boolean", "Publish to the live domains.", False),
                **_BUILD,
                **_TEAM,
            },
        ),
        client_op(
            "deploy_vercel_branch",
            "deploy_branch",
            description="Deploy a branch or commit of the project's Git repository.",
            tags=(DEPLOYMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "branch": _p("string", "Branch or tag.", "main", True),
                "commit": _p("string", "Commit SHA. Omit for the latest.", ""),
                "production": _p("boolean", "Publish to the live domains.", False),
                **_TEAM,
            },
        ),
        client_op(
            "redeploy_vercel_deployment",
            "redeploy",
            description=(
                "Build a deployment again, for example after changing variables."
            ),
            tags=(DEPLOYMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "deployment": _DEPLOYMENT,
                "production": _p(
                    "boolean", "Omit to keep the environment it had.", False
                ),
                "latest_commit": _p(
                    "boolean", "Use the newest commit of its branch.", False
                ),
                **_TEAM,
            },
        ),
        client_op(
            "promote_vercel_deployment",
            "promote",
            description=(
                "Make a deployment the live site. A preview is built again with "
                "the production variables first."
            ),
            tags=(DEPLOYMENTS, MAIN),
            parallelizable=False,
            input_schema={"deployment": _DEPLOYMENT, **_TEAM},
        ),
        client_op(
            "rollback_vercel_project",
            "rollback",
            description=(
                "Point the live site at an earlier production deployment at once, "
                "without a build."
            ),
            tags=(DEPLOYMENTS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "deployment": _p(
                    "string", "Deployment to go back to. Omit for the previous one.", ""
                ),
                "reason": _p("string", "Why, for the history.", "Checkout is broken"),
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_build_logs",
            "get_build_logs",
            description="Read the build log of a deployment.",
            tags=(DEPLOYMENTS, MAIN),
            input_schema={
                "deployment": _DEPLOYMENT,
                "lines": _p("integer", "Lines from the end (default 100).", 100),
                "errors_only": _p("boolean", "Only error output.", False),
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_runtime_logs",
            "get_runtime_logs",
            description=(
                "Watch the live request and function logs of a deployment for some "
                "seconds. Older logs are in the Vercel dashboard."
            ),
            tags=(DEPLOYMENTS, MAIN),
            input_schema={
                "deployment": _DEPLOYMENT,
                "seconds": _p("integer", "How long to watch (5 to 60).", 15),
                **_TEAM,
            },
        ),
        client_op(
            "cancel_vercel_deployment",
            "cancel_deployment",
            description="Stop a deployment that is still building.",
            tags=(DEPLOYMENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"deployment": _DEPLOYMENT, **_TEAM},
        ),
        client_op(
            "delete_vercel_deployment",
            "delete_deployment",
            description="Delete a deployment permanently. Its URL stops working.",
            tags=(DEPLOYMENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"deployment": _DEPLOYMENT, **_TEAM},
        ),
        client_op(
            "list_vercel_deployment_files",
            "list_deployment_files",
            description="List the source files of a deployment.",
            tags=(DEPLOYMENTS,),
            input_schema={"deployment": _DEPLOYMENT, **_TEAM},
        ),
        client_op(
            "read_vercel_deployment_file",
            "read_deployment_file",
            description="Read one text file from a deployment's source.",
            tags=(DEPLOYMENTS,),
            input_schema={
                "deployment": _DEPLOYMENT,
                "path": _p("string", "File path.", "package.json", True),
                **_TEAM,
            },
        ),
    ]


def _env() -> List[Operation]:
    return [
        client_op(
            "list_vercel_env",
            "list_env",
            description="List a project's environment variables, without their values.",
            tags=(ENV, MAIN),
            input_schema={
                "project": _PROJECT,
                "git_branch": _p("string", "Only this preview branch.", "feature-1"),
                **_TEAM,
            },
        ),
        client_op(
            "set_vercel_env",
            "set_env",
            description=(
                "Create environment variables, or replace those that exist. They "
                "apply from the next deployment."
            ),
            tags=(ENV, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "variables": _VARIABLES,
                "environments": _ENVIRONMENTS,
                "sensitive": _SENSITIVE,
                "git_branch": _p(
                    "string", "One preview branch only (preview environment).", ""
                ),
                "comment": _p("string", "What they are for.", "Payment provider"),
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_env_value",
            "get_env_value",
            description="Read the value of one environment variable.",
            tags=(ENV,),
            input_schema={"project": _PROJECT, "variable": _VARIABLE, **_TEAM},
        ),
        client_op(
            "update_vercel_env",
            "update_env",
            description="Change one variable's value, environments, name or comment.",
            tags=(ENV,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "variable": _VARIABLE,
                "value": _p("string", "New value.", "https://api2.acme.dev"),
                "environments": _p(
                    "array", "production, preview, development.", ["production"]
                ),
                "name": _p("string", "New name.", "API_BASE"),
                "comment": _p("string", "New comment.", ""),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_env",
            "delete_env",
            description="Delete an environment variable permanently.",
            tags=(ENV, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, "variable": _VARIABLE, **_TEAM},
        ),
        client_op(
            "list_vercel_shared_env",
            "list_shared_env",
            description="List variables the team shares between projects.",
            tags=(ENV,),
            input_schema={
                "search": _p("string", "Part of the name.", "API"),
                "project_id": _p(
                    "string", "Only those linked to this project id.", "prj_2WjyKQmM8Zn"
                ),
                **_TEAM,
            },
        ),
        client_op(
            "create_vercel_shared_env",
            "create_shared_env",
            description="Create variables shared between projects.",
            tags=(ENV,),
            parallelizable=False,
            input_schema={
                "variables": _VARIABLES,
                "environments": _ENVIRONMENTS,
                "sensitive": _SENSITIVE,
                "project_ids": _p("array", "Project ids to link.", ["prj_2WjyKQmM8Zn"]),
                **_TEAM,
            },
        ),
        client_op(
            "update_vercel_shared_env",
            "update_shared_env",
            description="Change a shared variable, or link and unlink projects.",
            tags=(ENV,),
            parallelizable=False,
            input_schema={
                "variable_id": _p("string", "Variable id.", "env_2WjyKQmM8Zn", True),
                "value": _p("string", "New value.", ""),
                "environments": _p(
                    "array", "production, preview, development.", ["production"]
                ),
                "link_project_ids": _p(
                    "array", "Project ids to link.", ["prj_2WjyKQmM8Zn"]
                ),
                "unlink_project_ids": _p(
                    "array", "Project ids to unlink.", ["prj_9XyzKQmM8Zn"]
                ),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_shared_env",
            "delete_shared_env",
            description="Delete shared variables permanently, in every project.",
            tags=(ENV,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "variable_ids": _p("array", "Variable ids.", ["env_2WjyKQmM8Zn"], True),
                **_TEAM,
            },
        ),
    ]


def _domains() -> List[Operation]:
    redirect = {
        "redirect_to": _p("string", "Send visitors to this domain.", "acme.dev"),
        "redirect_status": _p("integer", "301, 302, 307 or 308.", 308),
        "git_branch": _p("string", "Serve this preview branch.", "staging"),
    }
    ttl = _p("integer", "Seconds (min 60, default 60).", 60)
    priority = _p("integer", "Priority, for MX records.", 10)
    return [
        client_op(
            "list_vercel_domains",
            "list_domains",
            description="List the team's domains.",
            tags=(DOMAINS, MAIN),
            input_schema={"limit": _LIMIT, "page": _PAGE, **_TEAM},
        ),
        client_op(
            "check_vercel_domain",
            "check_domain",
            description="Check a domain's DNS setup and get the records it still needs.",
            tags=(DOMAINS,),
            input_schema={"domain": _DOMAIN, **_TEAM},
        ),
        client_op(
            "price_vercel_domain",
            "price_domain",
            description="Check if a domain is free to buy, with its price in US dollars.",
            tags=(DOMAINS, MAIN),
            input_schema={"domain": _DOMAIN, **_TEAM},
        ),
        client_op(
            "add_vercel_domain",
            "add_domain",
            description="Add a domain the user already owns to the team.",
            tags=(DOMAINS,),
            parallelizable=False,
            input_schema={
                "domain": _DOMAIN,
                "use_vercel_dns": _p(
                    "boolean", "Also manage its DNS at Vercel.", False
                ),
                **_TEAM,
            },
        ),
        client_op(
            "remove_vercel_domain",
            "remove_domain",
            description="Remove a domain and its DNS records from the team.",
            tags=(DOMAINS,),
            parallelizable=False,
            destructive=True,
            input_schema={"domain": _DOMAIN, **_TEAM},
        ),
        client_op(
            "list_vercel_project_domains",
            "list_project_domains",
            description="List the domains of a project and whether they are verified.",
            tags=(DOMAINS,),
            input_schema={"project": _PROJECT, **_TEAM},
        ),
        client_op(
            "add_vercel_project_domain",
            "add_project_domain",
            description=(
                "Give a project a domain. Returns the DNS records to add when it "
                "is not set up yet."
            ),
            tags=(DOMAINS, MAIN),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "domain": _p("string", "Domain or subdomain.", "www.acme.dev", True),
                **redirect,
                **_TEAM,
            },
        ),
        client_op(
            "update_vercel_project_domain",
            "update_project_domain",
            description="Change where a project's domain redirects or its branch.",
            tags=(DOMAINS,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "domain": _DOMAIN,
                **redirect,
                "stop_redirect": _p("boolean", "Serve the project again.", False),
                **_TEAM,
            },
        ),
        client_op(
            "verify_vercel_project_domain",
            "verify_project_domain",
            description="Check a project domain again after its DNS was changed.",
            tags=(DOMAINS,),
            input_schema={"project": _PROJECT, "domain": _DOMAIN, **_TEAM},
        ),
        client_op(
            "remove_vercel_project_domain",
            "remove_project_domain",
            description="Take a domain off a project.",
            tags=(DOMAINS,),
            parallelizable=False,
            destructive=True,
            input_schema={"project": _PROJECT, "domain": _DOMAIN, **_TEAM},
        ),
        client_op(
            "list_vercel_dns_records",
            "list_dns_records",
            description="List the DNS records of a domain that uses Vercel DNS.",
            tags=(DOMAINS,),
            input_schema={
                "domain": _DOMAIN,
                "limit": _p("integer", "Results to return (max 100).", 100),
                "page": _PAGE,
                **_TEAM,
            },
        ),
        client_op(
            "create_vercel_dns_record",
            "create_dns_record",
            description="Add a DNS record to a domain that uses Vercel DNS.",
            tags=(DOMAINS,),
            parallelizable=False,
            input_schema={
                "domain": _DOMAIN,
                "type": _p(
                    "string",
                    "A, AAAA, ALIAS, CAA, CNAME, MX, NS, SRV or TXT.",
                    "A",
                    True,
                ),
                "name": _p("string", "Subdomain. Empty or @ for the root.", "api"),
                "value": _p("string", "Record value.", "76.76.21.21"),
                "ttl": ttl,
                "priority": priority,
                "srv": _p(
                    "object",
                    "For SRV records.",
                    {
                        "priority": 10,
                        "weight": 5,
                        "port": 5060,
                        "target": "sip.acme.dev",
                    },
                ),
                "comment": _p("string", "What it is for.", "API server"),
                **_TEAM,
            },
        ),
        client_op(
            "update_vercel_dns_record",
            "update_dns_record",
            description="Change a DNS record. Only the given fields change.",
            tags=(DOMAINS,),
            parallelizable=False,
            input_schema={
                "record_id": _p(
                    "string", "Record id.", "rec_V0fra8eEgQwEpFhYG2vTzC3K", True
                ),
                "name": _p("string", "Subdomain. @ for the root.", "api"),
                "value": _p("string", "New value.", "76.76.21.22"),
                "ttl": ttl,
                "priority": priority,
                "comment": _p("string", "New comment.", ""),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_dns_record",
            "delete_dns_record",
            description="Delete a DNS record permanently.",
            tags=(DOMAINS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "domain": _DOMAIN,
                "record_id": _p(
                    "string", "Record id.", "rec_V0fra8eEgQwEpFhYG2vTzC3K", True
                ),
                **_TEAM,
            },
        ),
    ]


def _aliases() -> List[Operation]:
    alias = _p("string", "Address, without https.", "beta.acme.dev", True)
    return [
        client_op(
            "list_vercel_aliases",
            "list_aliases",
            description="List addresses and the deployments they point to.",
            tags=(ALIASES,),
            input_schema={
                "project_id": _p("string", "Only this project id.", "prj_2WjyKQmM8Zn"),
                "domain": _p("string", "Only this domain.", "acme.dev"),
                "limit": _LIMIT,
                "page": _PAGE,
                **_TEAM,
            },
        ),
        client_op(
            "assign_vercel_alias",
            "assign_alias",
            description="Point an address at a deployment.",
            tags=(ALIASES,),
            parallelizable=False,
            input_schema={"deployment": _DEPLOYMENT, "alias": alias, **_TEAM},
        ),
        client_op(
            "delete_vercel_alias",
            "delete_alias",
            description="Delete an address. The deployment stays.",
            tags=(ALIASES,),
            parallelizable=False,
            destructive=True,
            input_schema={"alias": alias, **_TEAM},
        ),
    ]


def _firewall() -> List[Operation]:
    ip = _p("string", "IP address or range.", "203.0.113.7", True)
    return [
        client_op(
            "get_vercel_firewall",
            "get_firewall",
            description="Get a project's active firewall: rules and blocked IPs.",
            tags=(FIREWALL,),
            input_schema={"project": _PROJECT, **_TEAM},
        ),
        client_op(
            "set_vercel_attack_mode",
            "set_attack_mode",
            description=(
                "Turn on Attack Challenge Mode, which checks every visitor during "
                "an attack, or turn it off."
            ),
            tags=(FIREWALL,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "enabled": _p("boolean", "true turns it on.", True, True),
                "hours": _p("number", "How long it stays on (default 24).", 24),
                **_TEAM,
            },
        ),
        client_op(
            "block_vercel_ip",
            "block_ip",
            description="Block or challenge an IP address on a project's domain.",
            tags=(FIREWALL,),
            parallelizable=False,
            input_schema={
                "project": _PROJECT,
                "ip": ip,
                "hostname": _p("string", "Domain to protect.", "acme.dev", True),
                "action": _p(
                    "string", "deny (default), challenge, log or bypass.", "deny"
                ),
                "notes": _p("string", "Why.", "Login attempts"),
                **_TEAM,
            },
        ),
        client_op(
            "unblock_vercel_ip",
            "unblock_ip",
            description="Remove the firewall rules for an IP address.",
            tags=(FIREWALL,),
            parallelizable=False,
            input_schema={"project": _PROJECT, "ip": ip, **_TEAM},
        ),
        client_op(
            "list_vercel_firewall_events",
            "list_firewall_events",
            description="List what the firewall blocked or challenged recently.",
            tags=(FIREWALL,),
            input_schema={
                "project": _PROJECT,
                "hours": _p("number", "Hours back from now (default 24).", 24),
                "action": _p("string", "deny, challenge, log or rate_limit.", "deny"),
                "limit": _p("integer", "Results to return (max 5000).", 100),
                **_TEAM,
            },
        ),
    ]


def _analytics() -> List[Operation]:
    limit = _p("integer", "Rows per dimension (default 10, max 100).", 10)
    return [
        client_op(
            "get_vercel_traffic",
            "get_traffic",
            description=(
                "Get visitors and page views from Web Analytics, by day, page, "
                "country, referrer or device."
            ),
            tags=(ANALYTICS, MAIN),
            input_schema={
                "project": _PROJECT,
                **_WINDOW,
                "by": _p(
                    "string",
                    "One or two, comma separated: hour, day, week, month, "
                    "requestPath, route, country, referrerHostname, deviceType, "
                    "browserName, osName, utmSource, utmCampaign.",
                    "requestPath",
                ),
                "filter": _FILTER,
                "limit": limit,
                **_TEAM,
            },
        ),
        client_op(
            "count_vercel_visits",
            "count_visits",
            description="Count visitors and page views over a period.",
            tags=(ANALYTICS,),
            input_schema={
                "project": _PROJECT,
                "since": _p("string", "Start date.", "2026-12-01"),
                "until": _p("string", "End date.", "2026-12-25"),
                "filter": _FILTER,
                **_TEAM,
            },
        ),
        client_op(
            "get_vercel_custom_events",
            "get_custom_events",
            description="Get custom events from Web Analytics, such as sign-ups.",
            tags=(ANALYTICS,),
            input_schema={
                "project": _PROJECT,
                **_WINDOW,
                "by": _p(
                    "string",
                    "eventName (default) or any traffic dimension.",
                    "eventName",
                ),
                "filter": _FILTER,
                "limit": limit,
                **_TEAM,
            },
        ),
    ]


def _config() -> List[Operation]:
    return [
        client_op(
            "list_vercel_configs",
            "list_configs",
            description=(
                "List Global Configs (before: Edge Config), the key-value stores "
                "sites read at the edge."
            ),
            tags=(CONFIG,),
            input_schema={**_TEAM},
        ),
        client_op(
            "get_vercel_config_items",
            "get_config_items",
            description="Read all items of a Global Config.",
            tags=(CONFIG,),
            input_schema={"config_id": _CONFIG, **_TEAM},
        ),
        client_op(
            "create_vercel_config",
            "create_config",
            description="Create a Global Config.",
            tags=(CONFIG,),
            parallelizable=False,
            input_schema={
                "name": _p(
                    "string", "Name (letters, digits, _ and -).", "banner", True
                ),
                "items": _p("object", "First items.", {"greeting": "hello"}),
                **_TEAM,
            },
        ),
        client_op(
            "update_vercel_config_items",
            "update_config_items",
            description="Set or delete items of a Global Config. Live in seconds.",
            tags=(CONFIG,),
            parallelizable=False,
            input_schema={
                "config_id": _CONFIG,
                "set_items": _p("object", "Items to write.", {"sale": True}),
                "delete_keys": _p("array", "Keys to delete.", ["old_banner"]),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_config",
            "delete_config",
            description="Delete a Global Config permanently.",
            tags=(CONFIG,),
            parallelizable=False,
            destructive=True,
            input_schema={"config_id": _CONFIG, **_TEAM},
        ),
    ]


def _webhooks() -> List[Operation]:
    return [
        client_op(
            "list_vercel_webhooks",
            "list_webhooks",
            description="List webhooks.",
            tags=(WEBHOOKS,),
            input_schema={
                "project_id": _p("string", "Only this project id.", "prj_2WjyKQmM8Zn"),
                **_TEAM,
            },
        ),
        client_op(
            "create_vercel_webhook",
            "create_webhook",
            description=(
                "Send deployment and project events to a URL. Returns the signing "
                "secret, which Vercel shows only once."
            ),
            tags=(WEBHOOKS,),
            parallelizable=False,
            input_schema={
                "url": _p(
                    "string", "Public URL.", "https://acme.dev/hooks/vercel", True
                ),
                "events": _p(
                    "array",
                    "Such as deployment.created, deployment.succeeded, "
                    "deployment.error, deployment.promoted, project.created.",
                    ["deployment.error"],
                    True,
                ),
                "project_ids": _p(
                    "array", "Only these project ids.", ["prj_2WjyKQmM8Zn"]
                ),
                **_TEAM,
            },
        ),
        client_op(
            "delete_vercel_webhook",
            "delete_webhook",
            description="Delete a webhook permanently.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "webhook_id": _p("string", "Webhook id.", "hook_z7Kd3vQpT", True),
                **_TEAM,
            },
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_vercel_account",
            "get_account",
            description="Get the connected Vercel user and the team in use.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_vercel_teams",
            "list_teams",
            description="List the teams this connection can work in.",
            tags=(ACCOUNT, MAIN),
            input_schema={"limit": _p("integer", "Results to return (max 100).", 50)},
        ),
        client_op(
            "list_vercel_team_members",
            "list_team_members",
            description="List team members and their roles.",
            tags=(ACCOUNT,),
            input_schema={
                "search": _p("string", "Name, username or email.", "ada"),
                "role": _p("string", "OWNER, MEMBER, DEVELOPER, VIEWER...", "OWNER"),
                "limit": _p("integer", "Results to return (max 100).", 50),
                **_TEAM,
            },
        ),
        client_op(
            "list_vercel_activity",
            "list_activity",
            description="List recent activity: deployments, settings and domains.",
            tags=(ACCOUNT,),
            input_schema={
                "project_ids": _p(
                    "array", "Only these project ids.", ["prj_2WjyKQmM8Zn"]
                ),
                "since": _p(
                    "string", "From this time (ISO 8601).", "2026-12-24T00:00:00Z"
                ),
                "until": _p(
                    "string", "Up to this time (ISO 8601).", "2026-12-25T00:00:00Z"
                ),
                "limit": _p("integer", "Results to return (max 100).", 30),
                **_TEAM,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_projects(),
        *_deployments(),
        *_env(),
        *_domains(),
        *_aliases(),
        *_firewall(),
        *_analytics(),
        *_config(),
        *_webhooks(),
        *_account(),
    ]
