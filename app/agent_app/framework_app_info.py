"""What an Agent App's panel shows about it: its facts, and what an agent can
do in it.

Everything is read from what every Agent App has: its manifest, its declared
operations and events, its manual, and what the framework records beside it.
An app connected by URL has no files here, so it is asked the same over its
own describe surface. No app carries anything for this panel.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout

from app.agent_app import framework
from app.agent_app.framework_commands import command
from app.agent_app.framework_connections import connection_transport
from app.agent_app.framework_maintenance import housekeeping

# How a command of an app acts: it only reads, it changes the app, the app
# holds it until the person decides (a proposal), or the agent must ask the
# person first (the framework's `destructive` operations).
READ, CHANGE, PROPOSE, ASK = "read", "change", "propose", "ask"

# A manual's line for one operation: "- `items.list` *(read-only)*: What it does. Params: ..."
# Some manuals put a dash where this one has the last colon.
_MANUAL_OPERATION = re.compile(
    r"^- `(?P<name>[\w.-]+)`(?: \*\([^)]*\)\*)?(?::| \u2014) (?P<text>.*)$", re.M
)
_PARAMETERS = re.compile(r" Params: .*$")
# The marketplace's apps mark an operation whose change waits for a person,
# before its parameters or after them.
_PROPOSAL = re.compile(r"\s*\[Proposal[^\]]*\]\.?")
# One parameter in a describe signature: `--name <type>`, in brackets when optional.
_SIGNATURE_PARAMETER = re.compile(r"(\[)?--([\w-]+) <([^>]*)>")
# A heading in an app's requirements. The template names a section in a comment
# where the app words the heading its own way.
_HEADING = re.compile(r"#{1,3}\s+(.*)")
_HEADING_NAME = re.compile(r"<!--\s*a2app:\s*(.*?)\s*-->")
_POCKETBASE = re.compile(r"POCKETBASE_VERSION\s*=\s*[\"']([\d.]+)[\"']")


def _document(path: Path) -> dict:
    """A JSON object from an app's folder; empty when it is absent or damaged."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def _named(rows) -> list[dict]:
    return [
        row
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"]
    ]


def jobs(path: str) -> list[dict]:
    """The jobs a local app can ask an agent for, each {name, description}:
    the events it declares, and the capabilities its manifest describes."""
    root = Path(path)
    found = {}
    events = _document(root / "events.json").get("events")
    for event in events if isinstance(events, list) else []:
        if isinstance(event, dict) and isinstance(event.get("capability"), str):
            found[event["capability"]] = event.get("description")
    declared = _document(root / "manifest.json").get("capabilities")
    for name, value in (declared if isinstance(declared, dict) else {}).items():
        if isinstance(value, dict):
            found.setdefault(name, value.get("description"))
    return [
        {"name": name, "description": text if isinstance(text, str) and text else name}
        for name, text in found.items()
    ]


def code_locked(path: str) -> bool:
    """Whether the owner locked the app's code (see lock_code)."""
    return _document(Path(path) / "manifest.json").get("modificationLock") is True


def job_title(row: dict, job: str) -> str:
    """A job's name in words, as the app describes it."""
    if not row.get("connection"):
        for item in jobs(row["path"]):
            if item["name"] == job and item["description"] != job:
                return item["description"]
    return job.replace("_", " ").replace("-", " ").strip().capitalize()


def local_commands(path: str) -> list[dict]:
    """A local app's operations by module, in the order its manifest lists them."""
    root = Path(path)
    manual = {
        match["name"]: match["text"]
        for match in _MANUAL_OPERATION.finditer(_text(root / "AGENT_APP.md"))
    }
    groups = {
        module["name"]: {
            "name": module["name"],
            "summary": module.get("summary") or "",
            "commands": [],
        }
        for module in _named(_document(root / "manifest.json").get("modules"))
    }
    for operation in _named(_document(root / "operations.json").get("operations")):
        module = operation.get("module") or ""
        group = groups.setdefault(
            module, {"name": module, "summary": "", "commands": []}
        )
        text = manual.get(operation["name"]) or operation.get("description") or ""
        params = operation.get("params")
        group["commands"].append(
            {
                "name": operation["name"],
                "description": _PARAMETERS.sub("", _PROPOSAL.sub("", text)).strip(),
                "kind": ASK
                if operation.get("destructive")
                else READ
                if operation.get("readOnly")
                else PROPOSE
                if _PROPOSAL.search(text)
                else CHANGE,
                "params": [
                    {
                        "name": name,
                        "required": value.get("required") is True,
                        "description": value.get("description") or "",
                    }
                    for name, value in (
                        params if isinstance(params, dict) else {}
                    ).items()
                    if isinstance(value, dict)
                ],
            }
        )
    return [group for group in groups.values() if group["commands"]]


def described_commands(modules: list[dict]) -> list[dict]:
    """A connected app's operations by module, from its describe surface."""
    groups = [
        {
            "name": module["name"],
            "summary": module.get("summary") or "",
            "commands": [
                {
                    "name": operation["name"],
                    "description": _PROPOSAL.sub(
                        "", operation.get("summary") or ""
                    ).strip(),
                    "kind": ASK
                    if operation.get("destructive")
                    else READ
                    if operation.get("readOnly")
                    else PROPOSE
                    if _PROPOSAL.search(operation.get("summary") or "")
                    else CHANGE,
                    "params": [
                        {"name": name, "required": not optional, "description": kind}
                        for optional, name, kind in _SIGNATURE_PARAMETER.findall(
                            operation.get("signature") or ""
                        )
                    ],
                }
                for operation in _named(module.get("operations"))
                if not operation.get("blocked")
            ],
        }
        for module in _named(modules)
    ]
    return [group for group in groups if group["commands"]]


async def commands(host, path: str, app_id: str) -> list[dict]:
    row = await host.known(path, app_id)
    if not row.get("connection"):
        return await asyncio.to_thread(local_commands, row["path"])
    cli = await asyncio.to_thread(framework.configured_cli)
    modules = json.loads(await connection_transport(cli, path, app_id, "commands"))
    return described_commands(modules)


def _version(value) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value or ""))


def _purpose(requirements: str) -> str:
    """The first sentence under Purpose in an app's requirements, which are
    written for the person."""
    words = []
    inside = False
    for line in requirements.splitlines():
        heading = _HEADING.match(line)
        if heading:
            if inside:
                break
            name = _HEADING_NAME.search(heading[1])
            inside = (name[1] if name else heading[1]).lower().startswith("purpose")
        elif inside and line.strip():
            words.extend(line.split())
        elif words:
            break
    text = " ".join(words)
    sentence = re.match(r".+?(?:[.!?](?=\s|$)|[。！？])", text)
    return sentence.group(0) if sentence else text


def _integrations(manifest: dict) -> list[dict]:
    """The accounts connected in CraftBot that this app may use."""
    from craftos_integrations import get_metadata

    declared = manifest.get("capabilities")
    names = declared.get("integrations") if isinstance(declared, dict) else None
    found = []
    for item in names if isinstance(names, list) else []:
        key = item.get("name") if isinstance(item, dict) else item
        if isinstance(key, str) and key:
            found.append(
                {"id": key, "name": (get_metadata(key) or {}).get("name") or key}
            )
    return found


async def _identity(row: dict) -> dict:
    """What the running app says it is; empty when it does not answer."""
    target = row["path"] if row.get("connection") else row.get("url")
    if not target or row.get("status") != "running":
        return {}
    try:
        async with ClientSession(timeout=ClientTimeout(total=5)) as session:
            async with session.get(f"{target}/api/_a2app") as response:
                identity = await response.json()
    except (ClientError, asyncio.TimeoutError, ValueError):
        return {}
    known = isinstance(identity, dict) and identity.get("a2app") is True
    return identity if known else {}


def _transports(manifest: dict, identity: dict) -> list[str]:
    """How agents reach the app, in its order. MCP only where it is served."""
    declared = identity.get("transports") or manifest.get("transports")
    if not isinstance(declared, list) or not declared:
        declared = ["cli", "mcp", "http"]
    return [
        kind
        for kind in declared
        if kind in {"cli", "http"} or (kind == "mcp" and identity.get("mcpUrl"))
    ]


async def info(host, path: str, app_id: str) -> dict:
    """What the app's own files say about it, at once. Only what is known is
    given a value."""
    row = await host.known(path, app_id)
    if row.get("connection"):
        connection = row["connection"]
        return {
            "address": row["path"],
            "account": connection.get("principalName") or connection.get("principal"),
            "accessUntil": connection.get("expiresAt"),
        }
    return await asyncio.to_thread(_file_info, row)


def _file_info(row: dict) -> dict:
    root = Path(row["path"])
    manifest = _document(root / "manifest.json")
    source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    pocketbase = _POCKETBASE.search(_text(root / "pb-fetch.mjs"))
    running = row["status"] == "running"
    return {
        "about": _purpose(_text(root / "reference" / "requirements.md")),
        "version": manifest.get("appVersion"),
        "builtFor": manifest.get("agentAppVersion"),
        "adapter": manifest.get("adapterVersion"),
        "address": row.get("url"),
        "startedAt": _document(root / ".a2app" / "serve.json").get("startedAt")
        if running
        else None,
        "signIn": manifest.get("authMode"),
        "transports": _transports(manifest, {}),
        "integrations": _integrations(manifest),
        "interface": _interface(root),
        "blueprint": _document(root / ".a2app" / "toolkit.json").get("id")
        or row.get("blueprint"),
        "pocketbase": pocketbase.group(1) if pocketbase else None,
        "source": {"kind": source.get("kind"), "url": _repository(source)},
        "installedAt": source.get("installedAt") or row.get("createdAt"),
        "codeLocked": manifest.get("modificationLock") is True,
        "path": row["path"],
        "manual": "AGENT_APP.md" if (root / "AGENT_APP.md").is_file() else None,
    }


async def live_info(host, path: str, app_id: str) -> dict:
    """What only the framework and the running app can tell. It takes a moment,
    so the panel asks for it apart from the rest (info)."""
    row = await host.known(path, app_id)
    if row.get("connection"):
        identity = await _identity(row)
        return {
            "protocol": identity.get("protocol"),
            "adapter": identity.get("adapterVersion"),
            "transports": _transports({}, identity),
        }
    cli = await asyncio.to_thread(framework.configured_cli)
    identity, about, package, manifest = await asyncio.gather(
        _identity(row),
        housekeeping(cli, row["path"], app_id, "about"),
        asyncio.to_thread(_document, cli.package_dir / "package.json"),
        asyncio.to_thread(_document, Path(row["path"]) / "manifest.json"),
    )
    shipped = about.get("adapterShipped")
    newer = _version(shipped) > _version(manifest.get("adapterVersion"))
    return {
        "framework": package.get("version"),
        "protocol": identity.get("protocol"),
        "adapterUpdate": shipped if newer else None,
        "transports": _transports(manifest, identity),
        "dataBytes": about.get("dataBytes"),
        "check": await check_state(host, row, about.get("check")),
    }


def _interface(root: Path) -> str | None:
    """The interface library the app's pages are written with, when it says."""
    for package in ("frontend/package.json", "package.json"):
        used = _document(root / package).get("dependencies")
        for name, label in (("react", "React"), ("vue", "Vue"), ("svelte", "Svelte")):
            if isinstance(used, dict) and isinstance(used.get(name), str):
                major = re.search(r"\d+", used[name])
                return f"{label} {major.group(0)}" if major else label
    return None


def _repository(source: dict) -> str | None:
    """The GitHub page an app was installed from, when it came from one."""
    match = re.fullmatch(
        r"github:([\w.-]+/[\w.-]+)", source.get("location") or ""
    ) or re.match(
        r"https://github\.com/([\w.-]+/[\w.-]+)", source.get("location") or ""
    )
    return f"https://github.com/{match.group(1)}" if match else None


# ── The safety check (`agent-app <app> validate`) ────────────────────────────


def check_steps(result: dict) -> list[dict]:
    """What the framework's gate did, step by step: {name, state, detail}."""
    document = result.get("data") or {}
    passed = [
        line[1:].strip().split(" — ")[0]
        for line in (result.get("stderr") or "").splitlines()
        if line.startswith("✓") and not line[1:].strip().startswith("Gate:")
    ]
    return [
        *({"name": name, "state": "passed", "detail": ""} for name in passed),
        *(
            {"name": x["step"], "state": "failed", "detail": x.get("message") or ""}
            for x in document.get("failures") or []
        ),
        *(
            {"name": x["step"], "state": "unchecked", "detail": x.get("reason") or ""}
            for x in document.get("unchecked") or []
        ),
    ]


async def check_state(host, row: dict, gate: dict | None) -> dict | None:
    """The last safety check: when it ran, and its steps when CraftBot ran it."""
    saved = host.store.get("check", host.app_key(row["path"], row["id"]))
    if saved and saved.get("ok") is False:
        return saved
    if not gate:
        return None
    steps = saved["steps"] if saved and saved.get("at") == gate["at"] else []
    return {"ok": True, "at": gate["at"], "steps": steps}


async def check(host, path: str, app_id: str) -> dict:
    """Run the framework's gate on the app and keep what it found."""
    row = await host.selected(path, app_id)
    result = await command("agent-app", [path, "validate"])
    steps = check_steps(result)
    if not steps:
        raise RuntimeError(
            result.get("stderr") or "The safety check could not run. Try again."
        )
    cli = await asyncio.to_thread(framework.configured_cli)
    gate = (await housekeeping(cli, path, app_id, "about")).get("check")
    ok = result["status"] == "success"
    host.store.put(
        "check",
        host.app_key(path, app_id),
        {
            "ok": ok,
            "at": gate["at"]
            if ok and gate
            else datetime.now().astimezone().isoformat(),
            "steps": steps,
        },
    )
    return await check_state(host, row, gate)


# ── The app's own files the framework owns ───────────────────────────────────


async def _keeping_consent(host, path: str, app_id: str, change):
    """Run a change CraftBot itself makes to an app's framework files. The
    person's permission for the app's requests covers the app as it was, so it
    carries over when nothing else changed."""
    from app.agent_app.framework_bridge import capability_fingerprint

    key = host.app_key(path, app_id)
    before = await asyncio.to_thread(capability_fingerprint, path)
    try:
        return await change()
    finally:
        saved = host.store.get("attachment", key)
        if saved and saved.get("capabilityFingerprint") == before:
            saved["capabilityFingerprint"] = await asyncio.to_thread(
                capability_fingerprint, path
            )
            host.store.put("attachment", key, saved)


async def lock_code(host, path: str, app_id: str, locked: bool) -> dict:
    """The owner's lock: with it on, the framework refuses every change to the
    app's code. The app itself goes on working."""
    await host.selected(path, app_id)
    cli = await asyncio.to_thread(framework.configured_cli)

    async def change():
        return await housekeeping(
            cli, path, app_id, "lock-code", "on" if locked else "off"
        )

    async with framework.lifecycle_lock(path):
        return await _keeping_consent(host, path, app_id, change)


async def update_adapter(host, path: str, app_id: str) -> dict:
    """Bring an app's A2App adapter to the one CraftBot ships, and restart a
    running app on it. If the app does not come back, it gets its old adapter
    back and runs on that."""
    async with framework.lifecycle_lock(path):
        row = await host.selected(path, app_id)
        if row["status"] not in {"running", "stopped"}:
            raise ValueError("The app is unavailable. Refresh its status.")
        if any(
            run["path"] == path and run["authority"].active
            for run in host.bridge.runs.values()
        ):
            raise ValueError(
                "Wait for this app’s active tasks to finish before updating it."
            )
        cli = await asyncio.to_thread(framework.configured_cli)

        async def restart(reason):
            for operation in ("stop", "start"):
                state = await framework.change_app_state_locked(
                    path, app_id, operation, preserve_shares=True, reason=reason
                )
                if state["status"] != "success":
                    raise RuntimeError(
                        state.get("message") or "The app did not restart."
                    )

        async def change():
            begun = await housekeeping(cli, path, app_id, "adapter-begin")
            try:
                result = await command(
                    "agent-app", [path, "adapter-sync"], _locked=True
                )
                if result["status"] != "success":
                    raise RuntimeError(result["stderr"])
                if row["status"] == "running":
                    await restart("adapter update")
            except Exception:
                await housekeeping(cli, path, app_id, "adapter-undo")
                if row["status"] == "running":
                    await restart("adapter update undone")
                raise
            await housekeeping(cli, path, app_id, "adapter-end")
            return begun

        result = await _keeping_consent(host, path, app_id, change)
    await host.changed()
    return {"version": result["version"]}


__all__ = [
    "check",
    "code_locked",
    "commands",
    "info",
    "job_title",
    "jobs",
    "live_info",
    "lock_code",
    "update_adapter",
]
