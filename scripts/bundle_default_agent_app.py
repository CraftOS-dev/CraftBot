#!/usr/bin/env python3
"""Refresh bundled Kanban from source.json's repository/ref (main by default).

Use --ref for a one-off candidate; it records the resolved commit and sourceRef
without changing the configured update ref. App and toolkit files are unmodified.

The bundle also carries blueprint-pocketbase-kit, which installed Marketplace
apps are built on. The Marketplace no longer keeps that kit, so it comes from the
fixed commit in source.json's "toolkit". An app on a blueprint the bundled
Agent-App framework ships needs no kit here.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import quote
from urllib.request import Request, urlopen
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
DESTINATION = REPO_ROOT / "app/data/default_agent_app"
APP_ID = "kanban-board"
FRAMEWORK = REPO_ROOT / "app/vendor/agent-app/agent-app-framework.zip"


def framework_toolkits() -> set[str]:
    """The blueprints the bundled Agent-App framework ships."""
    with zipfile.ZipFile(FRAMEWORK) as framework:
        return {
            name.split("/")[1]
            for name in framework.namelist()
            if re.fullmatch(r"toolkits/[^/]+/a2app\.toolkit\.json", name)
        }


def package_files(source: zipfile.ZipFile, root: str, prefix: str) -> dict[str, bytes]:
    """The files under one folder of a repository archive, checked as we go."""
    files = {}
    for member in source.infolist():
        if member.is_dir() or not member.filename.startswith(root + prefix):
            continue
        name = member.filename[len(root) :]
        parts = PurePosixPath(name).parts
        if (
            ".." in parts
            or "\\" in name
            or ":" in name
            or (member.external_attr >> 16) & 0o170000 == 0o120000
        ):
            raise ValueError("Unsafe marketplace archive entry")
        if set(parts) & {
            "node_modules",
            "pb_data",
            "pb_public",
            ".superuser",
            ".git",
            ".factory",
            ".snapshots",
            "logs",
            "credentials.json",
            "live.json",
            "dev.json",
            "gate-pass.json",
        }:
            raise ValueError(f"Unexpected runtime state in upstream: {name}")
        if name in files:
            raise ValueError("Duplicate marketplace archive entry")
        files[name] = source.read(member)
    return files


def toolkit_files(archive: bytes, toolkit: str) -> dict[str, bytes]:
    """The frozen kit's folder, from the repository as it was at its commit."""
    prefix = f"toolkits/{toolkit}/"
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        root = source.namelist()[0].split("/")[0] + "/"
        files = package_files(source, root, prefix)
        if json.loads(files[prefix + "a2app.toolkit.json"])["id"] != toolkit:
            raise ValueError("Marketplace toolkit declarations disagree")
        files.setdefault(prefix + "LICENSE", source.read(root + "LICENSE"))
    return files


def build_bundle(upstream: bytes, kit_archive: bytes, kit: str) -> bytes:
    """Package a one-app offline catalogue with the kit installed apps use."""
    with zipfile.ZipFile(io.BytesIO(upstream)) as source:
        root = source.namelist()[0].split("/")[0] + "/"
        catalogue = json.loads(source.read(root + "catalogue.json"))
        app = next(row for row in catalogue["apps"] if row["id"] == APP_ID)
        if app.get("folder") != APP_ID:
            raise ValueError("Unexpected marketplace app folder")
        files = package_files(source, root, APP_ID + "/")
        manifest = json.loads(files[APP_ID + "/manifest.json"])
        if not re.fullmatch(r"\d+\.\d+\.\d+", str(manifest.get("agentAppVersion", ""))):
            raise ValueError(
                "Kanban is still in the legacy format; await its framework release."
            )
        toolkit = json.loads(files[APP_ID + "/.a2app/toolkit.json"])["id"]
        if app.get("toolkit") != toolkit:
            raise ValueError("Marketplace toolkit declarations disagree")
        if toolkit != kit and toolkit not in framework_toolkits():
            raise ValueError(
                f"Kanban needs toolkit {toolkit!r}, which neither this bundle nor "
                "the bundled Agent-App framework ships."
            )
        files.setdefault(APP_ID + "/LICENSE", source.read(root + "LICENSE"))
        files["catalogue.json"] = (
            json.dumps({"apps": [app]}, indent=2) + "\n"
        ).encode()
    files.update(toolkit_files(kit_archive, kit))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in sorted(files.items()):
            member = zipfile.ZipInfo(name, date_time=(2026, 10, 31, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o100644 << 16
            bundle.writestr(member, data)
    return output.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ref", help="One-off source ref; future refreshes still use source.json's ref"
    )
    args = parser.parse_args()
    config = json.loads((DESTINATION / "source.json").read_text(encoding="utf-8"))
    kit = config["toolkit"]
    repository = config["repository"]
    update_ref = config.get("ref", "main")
    selected_ref = args.ref or update_ref

    def download(url):
        with urlopen(
            Request(url, headers={"User-Agent": "CraftBot-bundle"}), timeout=120
        ) as response:
            return response.read()

    commit = json.loads(
        download(
            f"https://api.github.com/repos/{repository}/commits/{quote(selected_ref, safe='')}",
        )
    )
    revision = commit["sha"]

    def archive(commit):
        return download(f"https://codeload.github.com/{repository}/zip/{commit}")

    bundle = build_bundle(archive(revision), archive(kit["revision"]), kit["id"])
    provenance = {
        "repository": repository,
        "ref": update_ref,
        "sourceRef": selected_ref,
        "revision": revision,
        "appId": APP_ID,
        "toolkit": kit,
        "sha256": hashlib.sha256(bundle).hexdigest(),
    }
    (DESTINATION / f"{APP_ID}.zip").write_bytes(bundle)
    (DESTINATION / "source.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Bundled {APP_ID} from {repository} at {revision}: {len(bundle):,} bytes")


if __name__ == "__main__":
    main()
