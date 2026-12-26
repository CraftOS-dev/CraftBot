"""Cloudflare client: domains, DNS, security, Workers, Pages, storage, email.

One account = one Cloudflare user (or API token) working in one Cloudflare
account. Domains can be named by their name or zone id. Every method returns
``{ok, result}`` or ``{error, details}``. How a request travels depends on how
the user connected; see ``_transport.py``.
"""

from __future__ import annotations

import ipaddress
import json as jsonlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from ._files import SiteFile, collect, content_type
from ._transport import (
    MAX_HOSTED_BODY,
    UPLOAD_TIMEOUT,
    CloudflareCredential,
    CloudflareError,
    Part,
    Transport,
)

logger = get_logger(__name__)

# Settings people ask about, read together by get_zone_settings.
COMMON_SETTINGS = (
    "ssl",
    "always_use_https",
    "min_tls_version",
    "security_level",
    "development_mode",
    "cache_level",
    "browser_cache_ttl",
    "always_online",
    "brotli",
    "http3",
    "ipv6",
    "websockets",
    "email_obfuscation",
    "hotlink_protection",
    "browser_check",
)
REDIRECTS = "http_request_dynamic_redirect"
FIREWALL = "http_request_firewall_custom"

# What get_top_traffic can group by, as the analytics API names it.
TOP_FIELDS = {
    "path": "clientRequestPath",
    "country": "clientCountryName",
    "status": "edgeResponseStatus",
    "host": "clientRequestHTTPHost",
    "referrer": "clientRefererHost",
    "device": "clientDeviceType",
    "browser": "userAgentBrowser",
    "cache": "cacheStatus",
    "ip": "clientIP",
}

CLOUDFLARE = IntegrationSpec(
    name="cloudflare",
    platform_id="cloudflare",
    cred_class=CloudflareCredential,
    cred_file="cloudflare.json",
)


# ── helpers ─────────────────────────────────────────────────────────────


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def fail(message: str, details: Any = None) -> Result:
    return {"error": message, "details": details}


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def compact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != {} and v != []}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def pick(source: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    return compact({k: source.get(k) for k in keys})


def seg(value: Any) -> str:
    return quote(str(value).strip(), safe="")


def is_id(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{32}", str(value or "").strip().lower()))


def utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def describe(error: CloudflareError, kind: str) -> str:
    """Cloudflare's own messages, with the step that fixes a refusal."""
    if error.status == 401 and not isinstance(error.body, dict):
        return str(error)
    body = error.body if isinstance(error.body, dict) else {}
    parts: List[str] = []
    codes = set()
    for item in body.get("errors") or []:
        if not isinstance(item, dict):
            continue
        codes.add(item.get("code"))
        for line in (item, *(item.get("error_chain") or [])):
            text = str(line.get("message") or "").strip().rstrip(".")
            if text and text not in parts:
                parts.append(text)
    message = "; ".join(parts) or str(error).split("\n")[0].rstrip(".")
    if error.status in (401, 403) or codes & {10000, 9109}:
        if kind == "oauth":
            return (
                f"{message}. This Cloudflare connection was not given that "
                "permission. Reconnect Cloudflare in Settings and choose Full access."
            )
        return (
            f"{message}. The API token does not have that permission, or not for this "
            "domain or account. The user edits it at "
            "dash.cloudflare.com/profile/api-tokens."
        )
    if codes & {6003, 6111}:
        return (
            f"{message}. The API token looks wrong. Reconnect Cloudflare in Settings."
        )
    return message


def lean_zone(zone: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            **pick(zone, "id", "name", "status", "paused", "type", "name_servers"),
            "plan": (zone.get("plan") or {}).get("name"),
            "account": (zone.get("account") or {}).get("name"),
        }
    )


def lean_record(record: Dict[str, Any]) -> Dict[str, Any]:
    return pick(
        record,
        "id",
        "type",
        "name",
        "content",
        "proxied",
        "ttl",
        "priority",
        "data",
        "comment",
    )


def modules_of(text: str) -> Dict[str, str]:
    """A Worker's code as files: Cloudflare sends modules as a form."""
    if not text.startswith("--"):
        return {"worker.js": text}
    boundary = text.split("\r\n", 1)[0]
    files: Dict[str, str] = {}
    for part in text.split(boundary)[1:]:
        head, found, body = part.partition("\r\n\r\n")
        name = re.search(r'\bfilename="([^"]+)"', head) or re.search(
            r'\bname="([^"]+)"', head
        )
        if found and name:
            files[name.group(1)] = body.removesuffix("\r\n")
    return files


def rule_target(value: str) -> Dict[str, str]:
    """An address, range, network or country as an IP rule's target."""
    text = str(value or "").strip()
    if re.fullmatch(r"(?i)as\d+", text):
        return {"target": "asn", "value": text.upper()}
    if re.fullmatch(r"[A-Za-z]{2}", text):
        return {"target": "country", "value": text.upper()}
    try:
        if "/" in text:
            return {
                "target": "ip_range",
                "value": str(ipaddress.ip_network(text, strict=False)),
            }
        address = ipaddress.ip_address(text)
    except ValueError:
        raise ValueError(
            f"{value} is not an IP address, range, AS number or two-letter country."
        )
    return {"target": "ip" if address.version == 4 else "ip6", "value": text}


def redirect_rule(
    source: str, target: str, status: int, keep_query: bool, name: Optional[str]
) -> Dict[str, Any]:
    """A redirect from a URL to a URL. ``*`` in the source matches anything
    and is ``${1}``, ``${2}`` and so on in the target."""
    for label, url in (("from_url", source), ("to_url", target)):
        if '"' in url or "\\" in url:
            raise ValueError(f"{label} must not contain quotes or backslashes.")
    if "://" not in source:
        source = f"http*://{source}"
        # The scheme takes the first wildcard, so the user's own move up one.
        target = re.sub(
            r"\$\{(\d+)\}", lambda m: "${" + str(int(m.group(1)) + 1) + "}", target
        )
    if "://" not in target:
        target = f"https://{target}"
    if "${" in target:
        to = {
            "expression": f'wildcard_replace(http.request.full_uri, r"{source}", '
            f'r"{target}")'
        }
    else:
        to = {"value": target}
    return {
        "action": "redirect",
        "expression": f'(http.request.full_uri wildcard r"{source}")',
        "description": name or f"{source} to {target}",
        "enabled": True,
        "action_parameters": {
            "from_value": {
                "status_code": status,
                "target_url": to,
                "preserve_query_string": keep_query,
            }
        },
    }


@register_client
class CloudflareClient(BasePlatformClient):
    spec = CLOUDFLARE
    PLATFORM_ID = CLOUDFLARE.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[CloudflareCredential] = None
        self._transport: Optional[Transport] = None
        self._zones: Dict[str, str] = {}  # name -> id

    # ── credential plumbing ──────────────────────────────────────────

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        known = CloudflareCredential.__dataclass_fields__
        self._cred = CloudflareCredential(
            **{k: v for k, v in credential.items() if k in known}
        )
        self._transport = Transport(self._cred, persist)
        self._zones = {}

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> CloudflareCredential:
        if self._cred is None:
            raise RuntimeError("client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Cloudflare has no messages.")

    # ── calls ────────────────────────────────────────────────────────

    def _raw(self, method: str, path: str, **kwargs: Any) -> Result:
        """The response body as it came."""
        cred = self._load()
        try:
            reply = self._transport.send(method, path, **kwargs)
        except CloudflareError as e:
            details = {"status": e.status, "body": e.body} if e.status else None
            return fail(describe(e, cred.kind), details)
        return ok(reply.body)

    def _call(self, method: str, path: str, **kwargs: Any) -> Result:
        """The ``result`` of Cloudflare's envelope."""
        reply = self._raw(method, path, **kwargs)
        if "error" in reply:
            return reply
        body = reply["result"]
        if isinstance(body, dict) and "result" in body and "success" in body:
            return ok(body["result"])
        return ok(body)

    def _page(self, path: str, params: Dict[str, Any]) -> Result:
        """A list with what is needed to read the next page."""
        reply = self._raw("GET", path, params=params)
        if "error" in reply:
            return reply
        body = reply["result"] if isinstance(reply["result"], dict) else {}
        info = body.get("result_info") or {}
        more: Dict[str, Any] = {}
        if info.get("cursor"):
            more["next_cursor"] = info["cursor"]
        elif info.get("total_pages") and info.get("page", 1) < info["total_pages"]:
            more["next_page"] = info["page"] + 1
        elif info.get("total_count") and info.get("per_page"):
            if info.get("page", 1) * info["per_page"] < info["total_count"]:
                more["next_page"] = info.get("page", 1) + 1
        return ok({"rows": body.get("result") or [], "more": more})

    @staticmethod
    def _missing(result: Result) -> bool:
        details = result.get("details")
        return isinstance(details, dict) and details.get("status") == 404

    def _account(self, account_id: Optional[str]) -> str:
        chosen = (account_id or self._load().account_id or "").strip()
        if chosen:
            return chosen
        found = self._call("GET", "/accounts", params={"per_page": 50})
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"] or []
        if len(rows) == 1:
            return rows[0]["id"]
        names = ", ".join(f"{a.get('name')} ({a.get('id')})" for a in rows)
        raise ValueError(f"Choose the account with account_id: {names or 'none found'}")

    def _zone(self, zone: str) -> str:
        """A zone id from an id, a domain name, or any name inside a domain."""
        text = str(zone or "").strip().lower().rstrip(".")
        if "://" in text:
            text = text.split("://", 1)[1]
        text = text.split("/", 1)[0]
        if not text:
            raise ValueError("Name the domain.")
        if is_id(text):
            return text
        labels = text.split(".")
        for start in range(len(labels) - 1):
            name = ".".join(labels[start:])
            if name in self._zones:
                return self._zones[name]
            found = self._call("GET", "/zones", params={"name": name})
            if "error" in found:
                raise ValueError(found["error"])
            if found["result"]:
                self._zones[name] = found["result"][0]["id"]
                return self._zones[name]
        raise ValueError(f"{zone} is not a domain in this Cloudflare connection.")

    # ── domains ──────────────────────────────────────────────────────

    def list_zones(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        per_page: int = 50,
    ) -> Result:
        result = self._page(
            "/zones",
            {
                "name": f"contains:{search}" if search else None,
                "status": status,
                "page": page,
                "per_page": min(max(int(per_page), 5), 50),
            },
        )
        if "error" in result:
            return result
        rows = result["result"]
        return ok({"zones": [lean_zone(z) for z in rows["rows"]], **rows["more"]})

    def get_zone(self, zone: str) -> Result:
        result = self._call("GET", f"/zones/{self._zone(zone)}")
        return result if "error" in result else ok(lean_zone(result["result"]))

    def add_zone(self, domain: str, account_id: Optional[str] = None) -> Result:
        result = self._call(
            "POST",
            "/zones",
            json={
                "name": domain,
                "type": "full",
                "account": {"id": self._account(account_id)},
            },
        )
        if "error" in result:
            return result
        out = lean_zone(result["result"])
        servers = " and ".join(out.get("name_servers") or [])
        out["next_step"] = (
            f"At the registrar, replace the nameservers with {servers}. Check the DNS "
            "records here first, so nothing goes offline."
        )
        return ok(out)

    def delete_zone(self, zone: str) -> Result:
        zone_id = self._zone(zone)
        result = self._call("DELETE", f"/zones/{zone_id}")
        self._zones = {}
        return result if "error" in result else ok({"deleted": zone})

    def get_zone_settings(
        self, zone: str, settings: Optional[List[str]] = None
    ) -> Result:
        zone_id = self._zone(zone)
        names = [str(s) for s in settings or COMMON_SETTINGS]

        def read(name: str) -> Result:
            return self._call("GET", f"/zones/{zone_id}/settings/{seg(name)}")

        with ThreadPoolExecutor(max_workers=5) as pool:
            answers = list(pool.map(read, names))
        values, problems = {}, {}
        for name, answer in zip(names, answers):
            if "error" in answer:
                problems[name] = answer["error"]
            else:
                body = answer["result"] or {}
                values[name] = body.get("value", body.get("enabled"))
        if not values:
            return fail(next(iter(problems.values()), "No settings were read."))
        return ok(clean({"settings": values, "not_read": problems or None}))

    def update_zone_setting(self, zone: str, setting: str, value: Any) -> Result:
        result = self._call(
            "PATCH",
            f"/zones/{self._zone(zone)}/settings/{seg(setting)}",
            json={"value": value},
        )
        if "error" in result:
            return result
        return ok({"setting": setting, "value": (result["result"] or {}).get("value")})

    def purge_cache(
        self,
        zone: str,
        urls: Optional[List[str]] = None,
        prefixes: Optional[List[str]] = None,
        hosts: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        everything: bool = False,
    ) -> Result:
        given = clean(
            {
                "files": urls or None,
                "prefixes": prefixes or None,
                "hosts": hosts or None,
                "tags": tags or None,
                "purge_everything": True if everything else None,
            }
        )
        if len(given) != 1:
            return fail("Give one of urls, prefixes, hosts, tags or everything.")
        result = self._call(
            "POST", f"/zones/{self._zone(zone)}/purge_cache", json=given
        )
        return result if "error" in result else ok({"purged": given})

    # ── DNS ──────────────────────────────────────────────────────────

    def list_dns_records(
        self,
        zone: str,
        type: Optional[str] = None,
        name: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        per_page: int = 100,
    ) -> Result:
        result = self._page(
            f"/zones/{self._zone(zone)}/dns_records",
            {
                "type": type.upper() if type else None,
                "name.exact": name,
                "search": search,
                "page": page,
                "per_page": min(max(int(per_page), 5), 1000),
            },
        )
        if "error" in result:
            return result
        rows = result["result"]
        return ok({"records": [lean_record(r) for r in rows["rows"]], **rows["more"]})

    def create_dns_record(
        self,
        zone: str,
        type: str,
        name: str,
        content: Optional[str] = None,
        proxied: Optional[bool] = None,
        ttl: Optional[int] = None,
        priority: Optional[int] = None,
        data: Optional[Dict[str, Any]] = None,
        comment: Optional[str] = None,
    ) -> Result:
        kind = str(type or "").upper()
        if not content and not data:
            return fail("Give content, or data for SRV, CAA and similar records.")
        body = clean(
            {
                "type": kind,
                "name": name or "@",
                "content": content,
                "proxied": proxied,
                "ttl": int(ttl) if ttl else 1,  # 1 = automatic
                "priority": priority,
                "data": data,
                "comment": comment,
            }
        )
        if kind == "MX" and priority is None:
            body["priority"] = 10
        result = self._call("POST", f"/zones/{self._zone(zone)}/dns_records", json=body)
        return result if "error" in result else ok(lean_record(result["result"]))

    def _record(self, zone_id: str, record: str) -> Result:
        """A record by id, or by name when only one has it."""
        if is_id(record):
            return self._call("GET", f"/zones/{zone_id}/dns_records/{record}")
        found = self._call(
            "GET", f"/zones/{zone_id}/dns_records", params={"name.exact": record}
        )
        if "error" in found:
            return found
        rows = found["result"] or []
        if len(rows) == 1:
            return ok(rows[0])
        if not rows:
            return fail(f"There is no DNS record named {record}.")
        choices = "; ".join(f"{r['id']} ({r['type']} {r['content']})" for r in rows)
        return fail(f"Several records are named {record}. Use an id: {choices}")

    def update_dns_record(
        self,
        zone: str,
        record: str,
        content: Optional[str] = None,
        name: Optional[str] = None,
        proxied: Optional[bool] = None,
        ttl: Optional[int] = None,
        priority: Optional[int] = None,
        data: Optional[Dict[str, Any]] = None,
        comment: Optional[str] = None,
    ) -> Result:
        changes = clean(
            {
                "content": content,
                "name": name,
                "proxied": proxied,
                "ttl": ttl,
                "priority": priority,
                "data": data,
                "comment": comment,
            }
        )
        if not changes:
            return fail("Give at least one field to change.")
        zone_id = self._zone(zone)
        found = self._record(zone_id, record)
        if "error" in found:
            return found
        current = found["result"]
        result = self._call(
            "PATCH",
            f"/zones/{zone_id}/dns_records/{current['id']}",
            json={"type": current["type"], **changes},
        )
        return result if "error" in result else ok(lean_record(result["result"]))

    def delete_dns_record(self, zone: str, record: str) -> Result:
        zone_id = self._zone(zone)
        found = self._record(zone_id, record)
        if "error" in found:
            return found
        current = found["result"]
        result = self._call("DELETE", f"/zones/{zone_id}/dns_records/{current['id']}")
        return result if "error" in result else ok({"deleted": lean_record(current)})

    def export_dns(self, zone: str, save_to: Optional[str] = None) -> Result:
        result = self._raw("GET", f"/zones/{self._zone(zone)}/dns_records/export")
        if "error" in result:
            return result
        text = result["result"]
        text = text if isinstance(text, str) else str(text)
        if not save_to:
            return ok({"zone_file": text})
        path = Path(save_to).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return ok({"file": str(path)})

    def import_dns(
        self, zone: str, file_path: str, proxied: Optional[bool] = None
    ) -> Result:
        path = Path(str(file_path)).expanduser()
        if not path.is_file():
            return fail(f"File not found: {file_path}")
        parts = [Part("file", path.read_bytes(), path.name, "text/plain")]
        if proxied is not None:
            parts.append(Part("proxied", b"true" if proxied else b"false"))
        return self._call(
            "POST", f"/zones/{self._zone(zone)}/dns_records/import", parts=parts
        )

    # ── rules: redirects and firewall ────────────────────────────────

    def _rules(self, zone_id: str, phase: str) -> Result:
        """The zone's rules of one kind: ``{id, rules}``; none yet is empty."""
        result = self._call(
            "GET", f"/zones/{zone_id}/rulesets/phases/{phase}/entrypoint"
        )
        if "error" in result:
            return ok({"id": "", "rules": []}) if self._missing(result) else result
        body = result["result"] or {}
        return ok({"id": body.get("id") or "", "rules": body.get("rules") or []})

    def _add_rule(self, zone: str, phase: str, rule: Dict[str, Any]) -> Result:
        zone_id = self._zone(zone)
        current = self._rules(zone_id, phase)
        if "error" in current:
            return current
        ruleset = current["result"]["id"]
        if ruleset:
            result = self._call(
                "POST", f"/zones/{zone_id}/rulesets/{ruleset}/rules", json=rule
            )
        else:
            result = self._call(
                "PUT",
                f"/zones/{zone_id}/rulesets/phases/{phase}/entrypoint",
                json={"rules": [rule]},
            )
        if "error" in result:
            return result
        rules = (result["result"] or {}).get("rules") or []
        made = next(
            (r for r in reversed(rules) if r.get("expression") == rule["expression"]),
            {},
        )
        return ok(compact({"id": made.get("id"), **rule}))

    def _delete_rule(self, zone: str, phase: str, rule_id: str) -> Result:
        zone_id = self._zone(zone)
        current = self._rules(zone_id, phase)
        if "error" in current:
            return current
        body = current["result"]
        if not any(r.get("id") == rule_id for r in body["rules"]):
            return fail(f"There is no rule {rule_id} on {zone}.")
        result = self._call(
            "DELETE", f"/zones/{zone_id}/rulesets/{body['id']}/rules/{seg(rule_id)}"
        )
        return result if "error" in result else ok({"deleted": rule_id})

    def _list_rules(self, zone: str, phase: str) -> Result:
        current = self._rules(self._zone(zone), phase)
        if "error" in current:
            return current
        return ok(
            {
                "rules": [
                    pick(
                        r,
                        "id",
                        "description",
                        "action",
                        "expression",
                        "enabled",
                        "action_parameters",
                    )
                    for r in current["result"]["rules"]
                ]
            }
        )

    def list_redirects(self, zone: str) -> Result:
        return self._list_rules(zone, REDIRECTS)

    def create_redirect(
        self,
        zone: str,
        from_url: str,
        to_url: str,
        status: int = 301,
        keep_query: bool = True,
        name: Optional[str] = None,
    ) -> Result:
        rule = redirect_rule(from_url, to_url, int(status), bool(keep_query), name)
        return self._add_rule(zone, REDIRECTS, rule)

    def delete_redirect(self, zone: str, rule_id: str) -> Result:
        return self._delete_rule(zone, REDIRECTS, rule_id)

    def list_firewall_rules(self, zone: str) -> Result:
        return self._list_rules(zone, FIREWALL)

    def create_firewall_rule(
        self, zone: str, name: str, expression: str, action: str = "managed_challenge"
    ) -> Result:
        return self._add_rule(
            zone,
            FIREWALL,
            {
                "action": action,
                "expression": expression,
                "description": name,
                "enabled": True,
            },
        )

    def delete_firewall_rule(self, zone: str, rule_id: str) -> Result:
        return self._delete_rule(zone, FIREWALL, rule_id)

    def list_ip_rules(self, zone: str, page: int = 1, per_page: int = 50) -> Result:
        result = self._page(
            f"/zones/{self._zone(zone)}/firewall/access_rules/rules",
            {"page": page, "per_page": min(max(int(per_page), 5), 1000)},
        )
        if "error" in result:
            return result
        rows = [
            {
                **pick(r, "id", "mode", "notes"),
                "value": (r.get("configuration") or {}).get("value"),
            }
            for r in result["result"]["rows"]
        ]
        return ok({"rules": rows, **result["result"]["more"]})

    def create_ip_rule(
        self, zone: str, value: str, action: str = "block", notes: Optional[str] = None
    ) -> Result:
        mode = "whitelist" if action == "allow" else action
        result = self._call(
            "POST",
            f"/zones/{self._zone(zone)}/firewall/access_rules/rules",
            json=clean(
                {"mode": mode, "configuration": rule_target(value), "notes": notes}
            ),
        )
        if "error" in result:
            return result
        return ok({"id": result["result"].get("id"), "value": value, "action": action})

    def delete_ip_rule(self, zone: str, rule: str) -> Result:
        """By rule id, or by the address it is for."""
        zone_id = self._zone(zone)
        base = f"/zones/{zone_id}/firewall/access_rules/rules"
        ids = [rule]
        if not is_id(rule):
            target = rule_target(rule)
            found = self._call(
                "GET", base, params={"configuration.value": target["value"]}
            )
            if "error" in found:
                return found
            ids = [r["id"] for r in found["result"] or []]
            if not ids:
                return fail(f"There is no rule for {rule} on {zone}.")
        for rule_id in ids:
            result = self._call("DELETE", f"{base}/{seg(rule_id)}")
            if "error" in result:
                return result
        return ok({"deleted": rule, "rules": len(ids)})

    # ── analytics ────────────────────────────────────────────────────

    def query_analytics(
        self, query: str, variables: Optional[Dict[str, Any]] = None
    ) -> Result:
        reply = self._raw(
            "POST", "/graphql", json={"query": query, "variables": variables or {}}
        )
        if "error" in reply:
            return reply
        body = reply["result"] if isinstance(reply["result"], dict) else {}
        problems = [
            str(e.get("message"))
            for e in body.get("errors") or []
            if isinstance(e, dict)
        ]
        if problems and not body.get("data"):
            return fail("; ".join(problems))
        return ok(body.get("data"))

    def _zone_series(self, data: Any, name: str) -> List[Dict[str, Any]]:
        zones = ((data or {}).get("viewer") or {}).get("zones") or [{}]
        return zones[0].get(name) or []

    def get_traffic(self, zone: str, days: int = 7) -> Result:
        """Requests, visitors, data and threats per day."""
        zone_id = self._zone(zone)
        today = datetime.now(timezone.utc).date()
        span = min(max(int(days), 1), 365)
        result = self.query_analytics(
            "query($zone: String!, $from: Date!, $to: Date!, $limit: Int!) {"
            " viewer { zones(filter: {zoneTag: $zone}) {"
            " httpRequests1dGroups(limit: $limit, orderBy: [date_ASC],"
            " filter: {date_geq: $from, date_leq: $to}) {"
            " dimensions { date }"
            " sum { requests pageViews bytes cachedRequests cachedBytes threats }"
            " uniq { uniques } } } } }",
            {
                "zone": zone_id,
                "from": str(today - timedelta(days=span - 1)),
                "to": str(today),
                "limit": span,
            },
        )
        if "error" in result:
            return result
        rows = [
            {
                "date": (g.get("dimensions") or {}).get("date"),
                "visitors": (g.get("uniq") or {}).get("uniques"),
                **(g.get("sum") or {}),
            }
            for g in self._zone_series(result["result"], "httpRequests1dGroups")
        ]
        totals = {
            key: sum(int(r.get(key) or 0) for r in rows)
            for key in ("requests", "pageViews", "bytes", "cachedRequests", "threats")
        }
        return ok({"days": rows, "totals": totals})

    def get_top_traffic(
        self, zone: str, by: str = "path", hours: float = 24, limit: int = 10
    ) -> Result:
        field = TOP_FIELDS.get(by)
        if field is None:
            return fail(f"by must be one of {', '.join(TOP_FIELDS)}.")
        now = datetime.now(timezone.utc)
        result = self.query_analytics(
            "query($zone: String!, $from: Time!, $to: Time!, $limit: Int!) {"
            " viewer { zones(filter: {zoneTag: $zone}) {"
            " httpRequestsAdaptiveGroups(limit: $limit, orderBy: [count_DESC],"
            " filter: {datetime_geq: $from, datetime_leq: $to}) {"
            f" count dimensions {{ {field} }} }} }} }} }}",
            {
                "zone": self._zone(zone),
                "from": utc(now - timedelta(hours=float(hours))),
                "to": utc(now),
                "limit": min(max(int(limit), 1), 100),
            },
        )
        if "error" in result:
            return result
        rows = [
            {by: (g.get("dimensions") or {}).get(field), "requests": g.get("count")}
            for g in self._zone_series(result["result"], "httpRequestsAdaptiveGroups")
        ]
        return ok({"top": rows})

    def get_security_events(
        self, zone: str, hours: float = 24, limit: int = 50
    ) -> Result:
        now = datetime.now(timezone.utc)
        fields = (
            "datetime action source ruleId clientIP clientCountryName "
            "clientRequestHTTPHost clientRequestPath userAgent"
        )
        result = self.query_analytics(
            "query($zone: String!, $from: Time!, $to: Time!, $limit: Int!) {"
            " viewer { zones(filter: {zoneTag: $zone}) {"
            " firewallEventsAdaptive(limit: $limit, orderBy: [datetime_DESC],"
            " filter: {datetime_geq: $from, datetime_leq: $to}) {"
            f" {fields} }} }} }} }}",
            {
                "zone": self._zone(zone),
                "from": utc(now - timedelta(hours=float(hours))),
                "to": utc(now),
                "limit": min(max(int(limit), 1), 1000),
            },
        )
        if "error" in result:
            return result
        events = self._zone_series(result["result"], "firewallEventsAdaptive")
        return ok({"events": compact(events)})

    # ── Workers ──────────────────────────────────────────────────────

    def _scripts(self, account: str) -> str:
        return f"/accounts/{seg(account)}/workers/scripts"

    def list_workers(self, account_id: Optional[str] = None) -> Result:
        result = self._call("GET", self._scripts(self._account(account_id)))
        if "error" in result:
            return result
        return ok(
            {
                "workers": [
                    pick(w, "id", "created_on", "modified_on", "handlers", "has_assets")
                    for w in result["result"] or []
                ]
            }
        )

    def _worker_urls(self, account: str, name: str) -> List[str]:
        urls = []
        own = self._call("GET", f"{self._scripts(account)}/{seg(name)}/subdomain")
        if "error" not in own and (own["result"] or {}).get("enabled"):
            base = self._call("GET", f"/accounts/{seg(account)}/workers/subdomain")
            if "error" not in base and (base["result"] or {}).get("subdomain"):
                urls.append(f"https://{name}.{base['result']['subdomain']}.workers.dev")
        domains = self._call(
            "GET", f"/accounts/{seg(account)}/workers/domains", params={"service": name}
        )
        if "error" not in domains:
            urls += [f"https://{d['hostname']}" for d in domains["result"] or []]
        return urls

    def get_worker(
        self, name: str, include_code: bool = True, account_id: Optional[str] = None
    ) -> Result:
        account = self._account(account_id)
        base = f"{self._scripts(account)}/{seg(name)}"
        settings = self._call("GET", f"{base}/settings")
        if "error" in settings:
            return settings
        body = settings["result"] or {}
        schedules = self._call("GET", f"{base}/schedules")
        crons = []
        if "error" not in schedules:
            crons = [
                s.get("cron")
                for s in (schedules["result"] or {}).get("schedules") or []
            ]
        out = {
            "name": name,
            "urls": self._worker_urls(account, name),
            "schedules": crons,
            **pick(
                body,
                "bindings",
                "compatibility_date",
                "compatibility_flags",
                "observability",
            ),
        }
        if include_code:
            code = self._raw("GET", f"{base}/content/v2")
            if "error" not in code and isinstance(code["result"], str):
                out["code"] = modules_of(code["result"])
        return ok(compact(out))

    def _publish(
        self, account: str, name: str, metadata: Dict[str, Any], files: List[Part]
    ) -> Result:
        """Upload a Worker version and give it its workers.dev address."""
        base = f"{self._scripts(account)}/{seg(name)}"
        parts = [
            Part(
                "metadata",
                jsonlib.dumps(metadata).encode("utf-8"),
                "metadata.json",
                "application/json",
            ),
            *files,
        ]
        result = self._call("PUT", base, parts=parts, timeout=UPLOAD_TIMEOUT)
        if "error" in result:
            return result
        out: Dict[str, Any] = {"name": name}
        state = self._call("GET", f"{base}/subdomain")
        if "error" not in state and not (state["result"] or {}).get("enabled"):
            urls = self._worker_urls(account, name)
            if not urls:  # a new Worker: make it reachable
                turned_on = self._call(
                    "POST", f"{base}/subdomain", json={"enabled": True}
                )
                if "error" in turned_on:
                    out["note"] = (
                        "Published, but it has no workers.dev address yet: "
                        f"{turned_on['error']}"
                    )
        out["urls"] = self._worker_urls(account, name)
        return ok(compact(out))

    def _current_worker(self, account: str, name: str) -> Dict[str, Any]:
        found = self._call("GET", f"{self._scripts(account)}/{seg(name)}/settings")
        return {} if "error" in found else found["result"] or {}

    def deploy_worker(
        self,
        name: str,
        code: Optional[str] = None,
        file_path: Optional[str] = None,
        variables: Optional[Dict[str, Any]] = None,
        bindings: Optional[List[Dict[str, Any]]] = None,
        compatibility_date: Optional[str] = None,
        compatibility_flags: Optional[List[str]] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        """Create or replace a Worker's code. Bindings, variables and secrets
        it already has stay, unless one of the same name is given."""
        if bool(code) == bool(file_path):
            return fail("Give either code or file_path.")
        if file_path:
            path = Path(file_path).expanduser()
            if not path.is_file():
                return fail(f"File not found: {file_path}")
            code = path.read_text(encoding="utf-8")
        account = self._account(account_id)
        current = self._current_worker(account, name)
        has_site = False
        if current:
            listed = self._call("GET", self._scripts(account))
            rows = [] if "error" in listed else listed["result"] or []
            has_site = any(w.get("id") == name and w.get("has_assets") for w in rows)
        given = list(bindings or [])
        for key, value in (variables or {}).items():
            if isinstance(value, str):
                given.append({"type": "plain_text", "name": key, "text": value})
            else:
                given.append({"type": "json", "name": key, "json": value})
        kept = sorted({b["type"] for b in current.get("bindings") or []})
        module = bool(re.search(r"^\s*export\b", code or "", re.MULTILINE))
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        metadata = clean(
            {
                "main_module" if module else "body_part": "worker.js",
                "bindings": given or None,
                "keep_bindings": kept or None,
                "keep_assets": has_site or None,
                "compatibility_date": compatibility_date
                or current.get("compatibility_date")
                or today,
                "compatibility_flags": compatibility_flags
                or current.get("compatibility_flags")
                or None,
                "observability": {"enabled": True},
            }
        )
        kind = "application/javascript+module" if module else "application/javascript"
        script = Part("worker.js", (code or "").encode("utf-8"), "worker.js", kind)
        return self._publish(account, name, metadata, [script])

    def deploy_site(
        self,
        folder: str,
        name: str,
        single_page_app: bool = False,
        account_id: Optional[str] = None,
    ) -> Result:
        """Publish a built site. Only files Cloudflare does not have yet are
        uploaded, in the groups it asks for."""
        site = collect(folder)
        account = self._account(account_id)
        keys = {f.name: f.sha() for f in site.files}
        session = self._call(
            "POST",
            f"{self._scripts(account)}/{seg(name)}/assets-upload-session",
            json={
                "manifest": {
                    f.name: {"hash": keys[f.name], "size": f.size} for f in site.files
                }
            },
        )
        if "error" in session:
            return session
        token = session["result"].get("jwt")
        groups = session["result"].get("buckets") or []
        by_key = {keys[f.name]: f for f in site.files}
        uploaded = 0
        for group in self._fit_groups(groups, by_key):
            sent = self._call(
                "POST",
                f"/accounts/{seg(account)}/workers/assets/upload",
                params={"base64": True},
                headers={"Authorization": f"Bearer {session['result'].get('jwt')}"},
                parts=[
                    Part(
                        key, by_key[key].encoded(), key, content_type(by_key[key].name)
                    )
                    for key in group
                ],
                timeout=UPLOAD_TIMEOUT,
            )
            if "error" in sent:
                return fail(f"Upload failed: {sent['error']}", sent["details"])
            token = (sent["result"] or {}).get("jwt") or token
            uploaded += len(group)
        config = clean(
            {
                "html_handling": "auto-trailing-slash",
                "not_found_handling": "single-page-application"
                if single_page_app
                else "404-page"
                if "/404.html" in keys
                else None,
                **site.settings,
            }
        )
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        result = self._publish(
            account,
            name,
            {"assets": {"jwt": token, "config": config}, "compatibility_date": today},
            [],
        )
        if "error" in result:
            return result
        return ok({**result["result"], **self._site_summary(site, uploaded)})

    def _fit_groups(
        self, groups: List[List[str]], files: Dict[str, SiteFile]
    ) -> List[List[str]]:
        """Cloudflare's upload groups, split where one would be too large for
        a connection made with Cloudflare sign-in."""
        if self._load().kind != "oauth":
            return groups
        out: List[List[str]] = []
        for group in groups:
            size = 0
            out.append([])
            for key in group:
                length = files[key].size * 4 // 3 + 4
                if out[-1] and size + length > MAX_HOSTED_BODY:
                    out.append([])
                    size = 0
                out[-1].append(key)
                size += length
        return out

    @staticmethod
    def _site_summary(site: Any, uploaded: int) -> Dict[str, Any]:
        out: Dict[str, Any] = {"files": len(site.files), "uploaded": uploaded}
        if site.env_files:
            out["left_out_env_files"] = site.env_files
        return out

    def delete_worker(self, name: str, account_id: Optional[str] = None) -> Result:
        base = self._scripts(self._account(account_id))
        result = self._call("DELETE", f"{base}/{seg(name)}")
        return result if "error" in result else ok({"deleted": name})

    def set_worker_secret(
        self, name: str, secret: str, value: str, account_id: Optional[str] = None
    ) -> Result:
        base = self._scripts(self._account(account_id))
        result = self._call(
            "PUT",
            f"{base}/{seg(name)}/secrets",
            json={"name": secret, "text": value, "type": "secret_text"},
        )
        return result if "error" in result else ok({"worker": name, "secret": secret})

    def delete_worker_secret(
        self, name: str, secret: str, account_id: Optional[str] = None
    ) -> Result:
        base = self._scripts(self._account(account_id))
        result = self._call("DELETE", f"{base}/{seg(name)}/secrets/{seg(secret)}")
        return result if "error" in result else ok({"deleted": secret})

    def set_worker_schedule(
        self, name: str, crons: List[str], account_id: Optional[str] = None
    ) -> Result:
        base = self._scripts(self._account(account_id))
        result = self._call(
            "PUT",
            f"{base}/{seg(name)}/schedules",
            json=[{"cron": c} for c in crons or []],
        )
        return result if "error" in result else ok({"worker": name, "crons": crons})

    def get_worker_logs(
        self,
        name: str,
        minutes: int = 60,
        errors_only: bool = False,
        search: Optional[str] = None,
        limit: int = 50,
        account_id: Optional[str] = None,
    ) -> Result:
        now = int(time.time() * 1000)
        filters = [
            {
                "key": "$metadata.service",
                "operation": "eq",
                "type": "string",
                "value": name,
            }
        ]
        if errors_only:
            filters.append(
                {"key": "$metadata.error", "operation": "exists", "type": "string"}
            )
        if search:
            filters.append(
                {
                    "key": "$metadata.message",
                    "operation": "includes",
                    "type": "string",
                    "value": search,
                }
            )
        account = self._account(account_id)
        result = self._call(
            "POST",
            f"/accounts/{seg(account)}/workers/observability/telemetry/query",
            json={
                "queryId": "craftbot-worker-logs",
                "view": "events",
                "dry": True,
                "limit": min(max(int(limit), 1), 100),
                "timeframe": {"from": now - max(int(minutes), 1) * 60000, "to": now},
                "parameters": {
                    "datasets": ["cloudflare-workers"],
                    "filterCombination": "and",
                    "filters": filters,
                },
            },
        )
        if "error" in result:
            return result
        found = ((result["result"] or {}).get("events") or {}).get("events") or []
        rows = []
        for event in found:
            meta = event.get("$metadata") or {}
            worker = event.get("$workers") or {}
            request = (worker.get("event") or {}).get("request") or {}
            stamp = event.get("timestamp")
            rows.append(
                {
                    "at": utc(datetime.fromtimestamp(stamp / 1000, timezone.utc))
                    if isinstance(stamp, (int, float))
                    else None,
                    "level": meta.get("level"),
                    "message": meta.get("message"),
                    "error": meta.get("error"),
                    "request": " ".join(
                        str(p) for p in (request.get("method"), request.get("url")) if p
                    ),
                    "outcome": worker.get("outcome"),
                }
            )
        return ok({"events": [clean(r) for r in rows]})

    def add_worker_domain(
        self, name: str, hostname: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call(
            "PUT",
            f"/accounts/{seg(self._account(account_id))}/workers/domains",
            json={
                "hostname": hostname,
                "service": name,
                "zone_id": self._zone(hostname),
                "environment": "production",
            },
        )
        return (
            result
            if "error" in result
            else ok({"worker": name, "url": f"https://{hostname}"})
        )

    def remove_worker_domain(
        self, hostname: str, account_id: Optional[str] = None
    ) -> Result:
        base = f"/accounts/{seg(self._account(account_id))}/workers/domains"
        found = self._call("GET", base, params={"hostname": hostname})
        if "error" in found:
            return found
        if not found["result"]:
            return fail(f"No Worker answers on {hostname}.")
        result = self._call("DELETE", f"{base}/{seg(found['result'][0]['id'])}")
        return result if "error" in result else ok({"removed": hostname})

    # ── Pages ────────────────────────────────────────────────────────

    def _pages(self, account_id: Optional[str], project: str = "") -> str:
        base = f"/accounts/{seg(self._account(account_id))}/pages/projects"
        return f"{base}/{seg(project)}" if project else base

    def list_pages(self, page: int = 1, account_id: Optional[str] = None) -> Result:
        result = self._page(self._pages(account_id), {"page": page, "per_page": 10})
        if "error" in result:
            return result
        rows = []
        for project in result["result"]["rows"]:
            latest = project.get("latest_deployment") or {}
            rows.append(
                compact(
                    {
                        **pick(project, "name", "domains", "production_branch"),
                        "source": (project.get("source") or {}).get("type"),
                        "latest_url": latest.get("url"),
                        "latest_at": latest.get("created_on"),
                    }
                )
            )
        return ok({"projects": rows, **result["result"]["more"]})

    def deploy_pages(
        self,
        folder: str,
        project: str,
        branch: Optional[str] = None,
        create: bool = False,
        account_id: Optional[str] = None,
    ) -> Result:
        """Publish a built site to a Pages project."""
        site = collect(folder)
        account = self._account(account_id)
        base = self._pages(account, project)
        found = self._call("GET", base)
        if "error" in found:
            if not self._missing(found):
                return found
            if not create:
                return fail(
                    f"There is no Pages project named {project}. Set create to true to "
                    "make it."
                )
            found = self._call(
                "POST",
                self._pages(account),
                json={"name": project, "production_branch": "main"},
            )
            if "error" in found:
                return found
        token = self._call("GET", f"{base}/upload-token")
        if "error" in token:
            return token
        signed = {"Authorization": f"Bearer {token['result']['jwt']}"}
        keys = {f.name: f.pages_key() for f in site.files}
        by_key = {keys[f.name]: f for f in site.files}
        hashes = list(by_key)
        missing = self._call(
            "POST",
            "/pages/assets/check-missing",
            json={"hashes": hashes},
            headers=signed,
        )
        if "error" in missing:
            return missing
        wanted = [by_key[key] for key in missing["result"] or [] if key in by_key]
        for group in self._pages_groups(wanted):
            sent = self._call(
                "POST",
                "/pages/assets/upload",
                headers=signed,
                json=[
                    {
                        "key": keys[f.name],
                        "value": f.encoded().decode("ascii"),
                        "metadata": {"contentType": content_type(f.name)},
                        "base64": True,
                    }
                    for f in group
                ],
                timeout=UPLOAD_TIMEOUT,
            )
            if "error" in sent:
                return fail(f"Upload failed: {sent['error']}", sent["details"])
        kept = self._call(
            "POST",
            "/pages/assets/upsert-hashes",
            json={"hashes": hashes},
            headers=signed,
        )
        if "error" in kept:
            return kept
        parts = [Part("manifest", jsonlib.dumps(keys).encode("utf-8"))]
        if branch:
            parts.append(Part("branch", branch.encode("utf-8")))
        for name, text in site.settings.items():
            parts.append(Part(name, text.encode("utf-8"), name, "text/plain"))
        result = self._call("POST", f"{base}/deployments", parts=parts)
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            compact(
                {
                    "project": project,
                    **pick(body, "id", "url", "environment", "aliases"),
                    **self._site_summary(site, len(wanted)),
                }
            )
        )

    @staticmethod
    def _pages_groups(files: List[SiteFile]) -> List[List[SiteFile]]:
        """Uploads of at most 10 MB and 1000 files, largest files first."""
        out: List[List[SiteFile]] = []
        size = 0
        for file in sorted(files, key=lambda f: -f.size):
            if not out or size + file.size > 10 * 1024 * 1024 or len(out[-1]) >= 1000:
                out.append([])
                size = 0
            out[-1].append(file)
            size += file.size
        return out

    def list_pages_deployments(
        self,
        project: str,
        environment: Optional[str] = None,
        page: int = 1,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._page(
            f"{self._pages(account_id, project)}/deployments",
            {"env": environment, "page": page, "per_page": 20},
        )
        if "error" in result:
            return result
        rows = []
        for item in result["result"]["rows"]:
            stage = item.get("latest_stage") or {}
            trigger = (item.get("deployment_trigger") or {}).get("metadata") or {}
            rows.append(
                compact(
                    {
                        **pick(item, "id", "url", "environment", "created_on"),
                        "stage": stage.get("name"),
                        "status": stage.get("status"),
                        "branch": trigger.get("branch"),
                        "commit_message": trigger.get("commit_message"),
                    }
                )
            )
        return ok({"deployments": rows, **result["result"]["more"]})

    def get_pages_logs(
        self,
        project: str,
        deployment_id: str,
        lines: int = 100,
        account_id: Optional[str] = None,
    ) -> Result:
        base = self._pages(account_id, project)
        result = self._call(
            "GET", f"{base}/deployments/{seg(deployment_id)}/history/logs"
        )
        if "error" in result:
            return result
        rows = [str(r.get("line") or "") for r in result["result"].get("data") or []]
        return ok({"log": "\n".join(rows[-max(int(lines), 1) :]), "lines": len(rows)})

    def rollback_pages(
        self, project: str, deployment_id: str, account_id: Optional[str] = None
    ) -> Result:
        base = self._pages(account_id, project)
        result = self._call("POST", f"{base}/deployments/{seg(deployment_id)}/rollback")
        if "error" in result:
            return result
        return ok({"project": project, "live": pick(result["result"], "id", "url")})

    def add_pages_domain(
        self, project: str, hostname: str, account_id: Optional[str] = None
    ) -> Result:
        """Give a Pages project a domain, with its DNS record when the domain
        is in this account and the name is free."""
        base = self._pages(account_id, project)
        result = self._call("POST", f"{base}/domains", json={"name": hostname})
        if "error" in result:
            return result
        out = pick(result["result"], "name", "status")
        found = self._call("GET", base)
        subdomain = (found.get("result") or {}).get("subdomain")
        if not subdomain:
            return ok(out)
        try:
            zone_id = self._zone(hostname)
        except ValueError:
            out["next_step"] = f"Add a CNAME record from {hostname} to {subdomain}."
            return ok(out)
        record = self.create_dns_record(
            zone_id, "CNAME", hostname, subdomain, proxied=True
        )
        if "error" in record:
            out["next_step"] = (
                f"Point {hostname} to {subdomain} with a CNAME record "
                f"({record['error']})."
            )
        else:
            out["dns_record"] = record["result"]
        return ok(out)

    def delete_pages_project(
        self, project: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call("DELETE", self._pages(account_id, project))
        return result if "error" in result else ok({"deleted": project})

    # ── R2 ───────────────────────────────────────────────────────────

    def _buckets(self, account_id: Optional[str], bucket: str = "") -> str:
        base = f"/accounts/{seg(self._account(account_id))}/r2/buckets"
        return f"{base}/{seg(bucket)}" if bucket else base

    def list_buckets(
        self,
        search: Optional[str] = None,
        cursor: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._page(
            self._buckets(account_id),
            {"name_contains": search, "cursor": cursor, "per_page": 100},
        )
        if "error" in result:
            return result
        rows = result["result"]["rows"]
        rows = rows.get("buckets") or [] if isinstance(rows, dict) else rows
        return ok({"buckets": compact(rows), **result["result"]["more"]})

    def create_bucket(
        self,
        name: str,
        location: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        return self._call(
            "POST",
            self._buckets(account_id),
            json=clean({"name": name, "locationHint": location}),
        )

    def delete_bucket(self, bucket: str, account_id: Optional[str] = None) -> Result:
        result = self._call("DELETE", self._buckets(account_id, bucket))
        return result if "error" in result else ok({"deleted": bucket})

    def set_bucket_public(
        self, bucket: str, public: bool, account_id: Optional[str] = None
    ) -> Result:
        result = self._call(
            "PUT",
            f"{self._buckets(account_id, bucket)}/domains/managed",
            json={"enabled": bool(public)},
        )
        if "error" in result:
            return result
        body = result["result"] or {}
        out = {"bucket": bucket, "public": bool(body.get("enabled"))}
        if body.get("enabled") and body.get("domain"):
            out["url"] = f"https://{body['domain']}"
        return ok(out)

    def list_objects(
        self,
        bucket: str,
        prefix: Optional[str] = None,
        folders: bool = False,
        cursor: Optional[str] = None,
        limit: int = 100,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._raw(
            "GET",
            f"{self._buckets(account_id, bucket)}/objects",
            params={
                "prefix": prefix,
                "delimiter": "/" if folders else None,
                "cursor": cursor,
                "per_page": min(max(int(limit), 1), 1000),
            },
        )
        if "error" in result:
            return result
        body = result["result"] or {}
        info = body.get("result_info") or {}
        rows = [
            pick(o, "key", "size", "last_modified", "storage_class")
            for o in body.get("result") or []
        ]
        out = {"objects": rows, "folders": info.get("delimited") or None}
        if info.get("is_truncated"):
            out["next_cursor"] = info.get("cursor")
        return ok(clean(out))

    def _object(self, account_id: Optional[str], bucket: str, key: str) -> str:
        path = quote(str(key).lstrip("/"), safe="/")
        return f"{self._buckets(account_id, bucket)}/objects/{path}"

    def upload_object(
        self,
        bucket: str,
        file_path: str,
        key: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        path = Path(str(file_path)).expanduser()
        if not path.is_file():
            return fail(f"File not found: {file_path}")
        name = key or path.name
        result = self._call(
            "PUT",
            self._object(account_id, bucket, name),
            content=path.read_bytes(),
            headers={"Content-Type": content_type(path.name)},
            timeout=UPLOAD_TIMEOUT,
        )
        if "error" in result:
            return result
        return ok({"bucket": bucket, "key": name, "size": path.stat().st_size})

    def download_object(
        self,
        bucket: str,
        key: str,
        save_dir: str,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._raw(
            "GET",
            self._object(account_id, bucket, key),
            raw=True,
            timeout=UPLOAD_TIMEOUT,
        )
        if "error" in result:
            return result
        return self._save(result["result"], save_dir, Path(key).name or "object")

    @staticmethod
    def _save(data: bytes, save_dir: str, name: str) -> Result:
        folder = Path(save_dir).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "file"
        target = folder / safe
        for n in range(1, 10000):
            try:
                with open(target, "xb") as f:
                    f.write(data)
                return ok({"file": str(target), "size": len(data)})
            except FileExistsError:
                target = folder / f"{Path(safe).stem} ({n}){Path(safe).suffix}"
        return fail(f"Too many files named {safe}.")

    def delete_object(
        self, bucket: str, key: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call("DELETE", self._object(account_id, bucket, key))
        return result if "error" in result else ok({"deleted": key})

    # ── D1 ───────────────────────────────────────────────────────────

    def _databases(self, account_id: Optional[str]) -> str:
        return f"/accounts/{seg(self._account(account_id))}/d1/database"

    def list_databases(
        self,
        search: Optional[str] = None,
        page: int = 1,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._page(
            self._databases(account_id), {"name": search, "page": page, "per_page": 100}
        )
        if "error" in result:
            return result
        return ok(
            {"databases": compact(result["result"]["rows"]), **result["result"]["more"]}
        )

    def _database(self, database: str, account_id: Optional[str]) -> str:
        """Path of a database given by name or id."""
        base = self._databases(account_id)
        if re.fullmatch(r"[0-9a-f-]{36}", str(database).lower()):
            return f"{base}/{database}"
        found = self._call("GET", base, params={"name": database, "per_page": 100})
        if "error" in found:
            raise ValueError(found["error"])
        for row in found["result"] or []:
            if row.get("name") == database:
                return f"{base}/{row['uuid']}"
        raise ValueError(f"There is no D1 database named {database}.")

    def create_database(
        self,
        name: str,
        location: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "POST",
            self._databases(account_id),
            json=clean({"name": name, "primary_location_hint": location}),
        )
        return result if "error" in result else ok(compact(result["result"]))

    def delete_database(
        self, database: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call("DELETE", self._database(database, account_id))
        return result if "error" in result else ok({"deleted": database})

    def query_database(
        self,
        database: str,
        sql: str,
        params: Optional[List[Any]] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "POST",
            f"{self._database(database, account_id)}/query",
            json=clean({"sql": sql, "params": params or None}),
        )
        if "error" in result:
            return result
        out = []
        for part in result["result"] or []:
            meta = part.get("meta") or {}
            out.append(
                {
                    "rows": part.get("results") or [],
                    "changes": meta.get("changes"),
                    "rows_read": meta.get("rows_read"),
                    "rows_written": meta.get("rows_written"),
                }
            )
        return ok(out[0] if len(out) == 1 else out)

    # ── KV ───────────────────────────────────────────────────────────

    def _namespaces(self, account_id: Optional[str]) -> str:
        return f"/accounts/{seg(self._account(account_id))}/storage/kv/namespaces"

    def list_namespaces(
        self, page: int = 1, account_id: Optional[str] = None
    ) -> Result:
        result = self._page(
            self._namespaces(account_id), {"page": page, "per_page": 100}
        )
        if "error" in result:
            return result
        rows = [
            {"id": n.get("id"), "name": n.get("title")}
            for n in result["result"]["rows"]
        ]
        return ok({"namespaces": rows, **result["result"]["more"]})

    def _namespace(self, namespace: str, account_id: Optional[str]) -> str:
        base = self._namespaces(account_id)
        if is_id(namespace):
            return f"{base}/{namespace}"
        page = 1
        while True:
            found = self._page(base, {"page": page, "per_page": 100})
            if "error" in found:
                raise ValueError(found["error"])
            for row in found["result"]["rows"]:
                if row.get("title") == namespace:
                    return f"{base}/{row['id']}"
            page = found["result"]["more"].get("next_page") or 0
            if not page:
                raise ValueError(f"There is no KV namespace named {namespace}.")

    def create_namespace(self, name: str, account_id: Optional[str] = None) -> Result:
        result = self._call("POST", self._namespaces(account_id), json={"title": name})
        if "error" in result:
            return result
        return ok({"id": result["result"].get("id"), "name": name})

    def delete_namespace(
        self, namespace: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call("DELETE", self._namespace(namespace, account_id))
        return result if "error" in result else ok({"deleted": namespace})

    def list_keys(
        self,
        namespace: str,
        prefix: Optional[str] = None,
        cursor: Optional[str] = None,
        limit: int = 100,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._page(
            f"{self._namespace(namespace, account_id)}/keys",
            {
                "prefix": prefix,
                "cursor": cursor,
                "limit": min(max(int(limit), 10), 1000),
            },
        )
        if "error" in result:
            return result
        return ok(
            {"keys": compact(result["result"]["rows"]), **result["result"]["more"]}
        )

    def get_value(
        self,
        namespace: str,
        key: str,
        save_dir: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        base = self._namespace(namespace, account_id)
        result = self._raw("GET", f"{base}/values/{seg(key)}", raw=True)
        if "error" in result:
            return result
        data = result["result"]
        if save_dir:
            return self._save(data, save_dir, key)
        try:
            return ok({"key": key, "value": data.decode("utf-8")})
        except UnicodeDecodeError:
            return fail(
                f"{key} holds binary data ({len(data)} bytes). Give save_dir to save it."
            )

    def set_value(
        self,
        namespace: str,
        key: str,
        value: Any,
        expires_in_seconds: Optional[int] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        text = value if isinstance(value, str) else jsonlib.dumps(value)
        base = self._namespace(namespace, account_id)
        result = self._call(
            "PUT",
            f"{base}/values/{seg(key)}",
            params={"expiration_ttl": expires_in_seconds},
            content=text.encode("utf-8"),
            headers={"Content-Type": "application/octet-stream"},
        )
        return result if "error" in result else ok({"key": key, "size": len(text)})

    def delete_value(
        self, namespace: str, key: str, account_id: Optional[str] = None
    ) -> Result:
        base = self._namespace(namespace, account_id)
        result = self._call("DELETE", f"{base}/values/{seg(key)}")
        return result if "error" in result else ok({"deleted": key})

    # ── tunnels ──────────────────────────────────────────────────────

    def _tunnels(self, account_id: Optional[str]) -> str:
        return f"/accounts/{seg(self._account(account_id))}/cfd_tunnel"

    def list_tunnels(self, page: int = 1, account_id: Optional[str] = None) -> Result:
        result = self._page(
            self._tunnels(account_id),
            {"is_deleted": False, "page": page, "per_page": 50},
        )
        if "error" in result:
            return result
        rows = [
            pick(t, "id", "name", "status", "created_at", "conns_active_at")
            for t in result["result"]["rows"]
        ]
        return ok({"tunnels": rows, **result["result"]["more"]})

    def _tunnel(self, tunnel: str, account_id: Optional[str]) -> str:
        base = self._tunnels(account_id)
        if re.fullmatch(r"[0-9a-f-]{36}", str(tunnel).lower()):
            return f"{base}/{tunnel}"
        found = self._call("GET", base, params={"name": tunnel, "is_deleted": False})
        if "error" in found:
            raise ValueError(found["error"])
        if not found["result"]:
            raise ValueError(f"There is no tunnel named {tunnel}.")
        return f"{base}/{found['result'][0]['id']}"

    def create_tunnel(self, name: str, account_id: Optional[str] = None) -> Result:
        result = self._call(
            "POST",
            self._tunnels(account_id),
            json={"name": name, "config_src": "cloudflare"},
        )
        if "error" in result:
            return result
        out = pick(result["result"], "id", "name", "status")
        command = self.get_tunnel_command(out["id"], account_id)
        if "error" not in command:
            out.update(command["result"])
        return ok(out)

    def get_tunnel_command(
        self, tunnel: str, account_id: Optional[str] = None
    ) -> Result:
        result = self._call("GET", f"{self._tunnel(tunnel, account_id)}/token")
        if "error" in result:
            return result
        return ok({"command": f"cloudflared tunnel run --token {result['result']}"})

    def set_tunnel_route(
        self,
        tunnel: str,
        hostname: str,
        service: str,
        account_id: Optional[str] = None,
    ) -> Result:
        """Send a hostname through a tunnel to a local service, with its DNS
        record. Other routes of the tunnel stay."""
        base = self._tunnel(tunnel, account_id)
        zone_id = self._zone(hostname)
        found = self._call("GET", f"{base}/configurations")
        if "error" in found:
            return found
        config = (found["result"] or {}).get("config") or {}
        routes = config.get("ingress") or []
        named = [r for r in routes if r.get("hostname") not in (None, "", hostname)]
        rest = [r for r in routes if not r.get("hostname")]
        config["ingress"] = [
            *named,
            {"hostname": hostname, "service": service},
            *(rest or [{"service": "http_status:404"}]),
        ]
        result = self._call("PUT", f"{base}/configurations", json={"config": config})
        if "error" in result:
            return result
        target = f"{base.rsplit('/', 1)[-1]}.cfargotunnel.com"
        out = {"hostname": hostname, "service": service}
        existing = self._call(
            "GET", f"/zones/{zone_id}/dns_records", params={"name.exact": hostname}
        )
        rows = existing.get("result") or [] if "error" not in existing else []
        if any(r.get("content") == target for r in rows):
            return ok(out)
        record = self.create_dns_record(
            zone_id, "CNAME", hostname, target, proxied=True
        )
        if "error" in record:
            out["next_step"] = (
                f"Point {hostname} to {target} with a proxied CNAME record "
                f"({record['error']})."
            )
        return ok(out)

    def delete_tunnel(self, tunnel: str, account_id: Optional[str] = None) -> Result:
        result = self._call("DELETE", self._tunnel(tunnel, account_id))
        return result if "error" in result else ok({"deleted": tunnel})

    # ── email routing ────────────────────────────────────────────────

    def list_email_rules(self, zone: str, account_id: Optional[str] = None) -> Result:
        """Whether email routing is on, its rules, and where they may send."""
        zone_id = self._zone(zone)
        state = self._call("GET", f"/zones/{zone_id}/email/routing")
        if "error" in state:
            return state
        rules = self._call(
            "GET", f"/zones/{zone_id}/email/routing/rules", params={"per_page": 50}
        )
        if "error" in rules:
            return rules
        rows = []
        for rule in rules["result"] or []:
            matcher = (rule.get("matchers") or [{}])[0]
            action = (rule.get("actions") or [{}])[0]
            rows.append(
                compact(
                    {
                        "id": rule.get("id") or rule.get("tag"),
                        "address": matcher.get("value")
                        or (
                            "every other address"
                            if matcher.get("type") == "all"
                            else None
                        ),
                        "action": action.get("type"),
                        "to": action.get("value"),
                        "enabled": rule.get("enabled"),
                    }
                )
            )
        out = {
            "enabled": bool((state["result"] or {}).get("enabled")),
            "status": (state["result"] or {}).get("status"),
            "rules": rows,
        }
        places = self._call(
            "GET",
            f"/accounts/{seg(self._account(account_id))}/email/routing/addresses",
            params={"per_page": 50},
        )
        if "error" not in places:
            out["destinations"] = [
                {"email": d.get("email"), "verified": bool(d.get("verified"))}
                for d in places["result"] or []
            ]
        return ok(out)

    def create_email_rule(
        self, zone: str, address: str, forward_to: str, turn_on: bool = False
    ) -> Result:
        zone_id = self._zone(zone)
        state = self._call("GET", f"/zones/{zone_id}/email/routing")
        if "error" in state:
            return state
        if not (state["result"] or {}).get("enabled"):
            if not turn_on:
                return fail(
                    f"Email routing is off for {zone}. Turning it on replaces the "
                    "domain's MX records, so mail stops reaching any other mail "
                    "service it uses. Ask the user, then set turn_on to true."
                )
            started = self._call("POST", f"/zones/{zone_id}/email/routing/dns", json={})
            if "error" in started:
                return started
        result = self._call(
            "POST",
            f"/zones/{zone_id}/email/routing/rules",
            json={
                "name": f"{address} to {forward_to}",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": address}],
                "actions": [{"type": "forward", "value": [forward_to]}],
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            {
                "id": body.get("id") or body.get("tag"),
                "address": address,
                "forward_to": forward_to,
            }
        )

    def delete_email_rule(self, zone: str, rule_id: str) -> Result:
        base = f"/zones/{self._zone(zone)}/email/routing/rules"
        result = self._call("DELETE", f"{base}/{seg(rule_id)}")
        return result if "error" in result else ok({"deleted": rule_id})

    def add_email_destination(
        self, email: str, account_id: Optional[str] = None
    ) -> Result:
        account = seg(self._account(account_id))
        result = self._call(
            "POST",
            f"/accounts/{account}/email/routing/addresses",
            json={"email": email},
        )
        if "error" in result:
            return result
        out: Dict[str, Any] = {
            "email": email,
            "verified": bool((result["result"] or {}).get("verified")),
        }
        if not out["verified"]:
            out["next_step"] = f"Cloudflare sent {email} a link to confirm it."
        return ok(out)

    # ── account ──────────────────────────────────────────────────────

    def get_account(self) -> Result:
        cred = self._load()
        accounts = self._call("GET", "/accounts", params={"per_page": 50})
        if "error" in accounts:
            return accounts
        return ok(
            compact(
                {
                    "email": cred.email,
                    "connected_with": "Cloudflare sign-in"
                    if cred.kind == "oauth"
                    else "API token",
                    "default_account": cred.account_id,
                    "accounts": [
                        pick(a, "id", "name") for a in accounts["result"] or []
                    ],
                }
            )
        )

    def list_activity(
        self,
        since: str,
        until: str,
        actor_email: Optional[str] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Result:
        result = self._page(
            f"/accounts/{seg(self._account(account_id))}/logs/audit",
            {
                "since": since,
                "before": until,
                "actor_email": actor_email,
                "limit": min(max(int(limit), 1), 1000),
                "cursor": cursor,
            },
        )
        if "error" in result:
            return result
        rows = []
        for item in result["result"]["rows"]:
            action, actor = item.get("action") or {}, item.get("actor") or {}
            resource = item.get("resource") or {}
            rows.append(
                compact(
                    {
                        "at": action.get("time"),
                        "what": action.get("description") or action.get("type"),
                        "result": action.get("result"),
                        "by": actor.get("email") or actor.get("type"),
                        "product": resource.get("product"),
                        "zone": (item.get("zone") or {}).get("name"),
                    }
                )
            )
        return ok({"events": rows, **result["result"]["more"]})

    def call_api(
        self,
        method: str,
        path: str,
        query: Optional[Dict[str, Any]] = None,
        body: Any = None,
    ) -> Result:
        """Any other endpoint. ``{account_id}`` in the path becomes the
        default account."""
        verb = str(method or "GET").upper()
        if verb not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            return fail(f"Unknown method {method}.")
        route = str(path or "").strip()
        for prefix in ("https://api.cloudflare.com", "/client/v4"):
            route = route[len(prefix) :] if route.startswith(prefix) else route
        if not route.startswith("/") or "://" in route or ".." in route:
            return fail(
                "path starts with /, for example /zones or /accounts/{account_id}."
            )
        if "{account_id}" in route:
            route = route.replace("{account_id}", seg(self._account(None)))
        reply = self._raw(verb, route, params=query, json=body)
        if "error" in reply:
            return reply
        answer = reply["result"]
        if isinstance(answer, bytes):
            return fail(f"The answer is binary ({len(answer)} bytes).")
        if isinstance(answer, dict) and "result" in answer and "success" in answer:
            return ok(
                clean(
                    {
                        "result": answer["result"],
                        "result_info": answer.get("result_info"),
                    }
                )
            )
        return ok(answer)
