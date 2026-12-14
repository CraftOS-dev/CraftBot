"""Obsidian vaults on disk: discovery, settings, files and link resolution.

- **Discovery.** Obsidian lists every vault it knows in ``obsidian.json``
  (``{"vaults": {<id>: {"path", "ts", "open"}}}``) in its config folder:
  ``%APPDATA%\\obsidian`` on Windows, ``~/Library/Application
  Support/obsidian`` on macOS, ``$XDG_CONFIG_HOME/obsidian`` (or the
  Flatpak and Snap equivalents) on Linux. A vault's name is its folder name.
- **Settings** live in the vault's config folder (``.obsidian`` unless the
  user overrode it): ``app.json`` (new note and attachment locations, link
  style), ``daily-notes.json``, ``templates.json``, ``core-plugins.json``,
  ``community-plugins.json``, ``types.json`` (property types),
  ``bookmarks.json``, ``workspace.json`` (open tabs) and community plugin
  data under ``plugins/<id>/data.json``.
- **Files.** Obsidian ignores every file and folder whose name starts with
  a dot, so the index does too (that keeps ``.obsidian`` and ``.trash``
  out).
- **Links** resolve the way Obsidian resolves them: an exact path from the
  vault root, then a path relative to the linking note, then by file name
  (``[[Plan]]`` finds ``Projects/Plan.md``), case-insensitively. When two
  files share a name, the one in the linking note's folder wins, then the
  shortest path.
"""

from __future__ import annotations

import json
import os
import posixpath
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

CONFIG_DIR = ".obsidian"
TRASH_DIR = ".trash"
NOTE_EXT = "md"
# Characters Obsidian refuses in file names (and that break links).
BAD_NAME_CHARS = '*"\\/<>:|?#^[]'


def iso_time(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""


# ════════════════════════════════════════════════════════════════════════
# Discovery
# ════════════════════════════════════════════════════════════════════════


def registry_files() -> List[Path]:
    home = Path.home()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return [Path(appdata) / "obsidian" / "obsidian.json"]
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "obsidian" / "obsidian.json"]
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    return [
        xdg / "obsidian" / "obsidian.json",
        xdg / "Obsidian" / "obsidian.json",
        home
        / ".var"
        / "app"
        / "md.obsidian.Obsidian"
        / "config"
        / "obsidian"
        / "obsidian.json",
        home
        / "snap"
        / "obsidian"
        / "current"
        / ".config"
        / "obsidian"
        / "obsidian.json",
    ]


def registered_vaults() -> List[Dict[str, Any]]:
    """Every vault Obsidian knows on this computer, most recent first."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for file in registry_files():
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        vaults = data.get("vaults") if isinstance(data, dict) else None
        if not isinstance(vaults, dict):
            continue
        for vault_id, info in vaults.items():
            if not isinstance(info, dict) or not info.get("path"):
                continue
            path = os.path.normpath(str(info["path"]))
            key = os.path.normcase(path)
            if key in seen:
                continue
            seen.add(key)
            ts = info.get("ts") or 0
            out.append(
                {
                    "id": str(vault_id),
                    "name": os.path.basename(path.rstrip("\\/")) or path,
                    "path": path,
                    "open": bool(info.get("open")),
                    "last_opened": iso_time(ts / 1000) if ts else "",
                    "exists": os.path.isdir(path),
                    "_ts": ts,
                }
            )
    out.sort(key=lambda v: (v["open"], v["_ts"]), reverse=True)
    for vault in out:
        vault.pop("_ts", None)
    return out


def find_config_dir(root: Path) -> str:
    """``.obsidian``, or the overridden config folder if that is the one
    in use (a dot-folder holding Obsidian's app.json)."""
    if (root / CONFIG_DIR).is_dir():
        return CONFIG_DIR
    try:
        for entry in os.scandir(root):
            if (
                entry.is_dir()
                and entry.name.startswith(".")
                and entry.name != TRASH_DIR
                and os.path.isfile(os.path.join(entry.path, "app.json"))
            ):
                return entry.name
    except OSError:
        pass
    return CONFIG_DIR


# ════════════════════════════════════════════════════════════════════════
# Settings
# ════════════════════════════════════════════════════════════════════════


class VaultSettings:
    """Reads the vault's Obsidian settings fresh, so edits in Obsidian apply."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.config_dir = find_config_dir(root)

    def json(self, name: str) -> Any:
        try:
            return json.loads(
                (self.root / self.config_dir / name).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return None

    def _obj(self, name: str) -> Dict[str, Any]:
        data = self.json(name)
        return data if isinstance(data, dict) else {}

    @property
    def app(self) -> Dict[str, Any]:
        return self._obj("app.json")

    @property
    def core_plugins(self) -> Optional[set]:
        """Enabled core plugin ids; None when the vault has no record yet."""
        data = self.json("core-plugins.json")
        if isinstance(data, list):
            return {str(x) for x in data}
        if isinstance(data, dict):
            return {str(k) for k, v in data.items() if v}
        return None

    def core_enabled(self, plugin: str, default: bool = True) -> bool:
        plugins = self.core_plugins
        return default if plugins is None else plugin in plugins

    @property
    def community_plugins(self) -> set:
        data = self.json("community-plugins.json")
        return {str(x) for x in data} if isinstance(data, list) else set()

    def plugin_data(self, plugin_id: str) -> Dict[str, Any]:
        return self._obj(f"plugins/{plugin_id}/data.json")

    @property
    def property_types(self) -> Dict[str, str]:
        types = self._obj("types.json").get("types")
        return (
            {str(k): str(v) for k, v in types.items()}
            if isinstance(types, dict)
            else {}
        )

    # ----- locations -----

    @property
    def new_note_folder(self) -> str:
        app = self.app
        if app.get("newFileLocation") == "folder":
            return clean_folder(app.get("newFileFolderPath") or "")
        return ""

    def attachment_folder(self, note_rel: str) -> str:
        """Where a new attachment for ``note_rel`` goes ("" = vault root)."""
        setting = str(self.app.get("attachmentFolderPath") or "/").strip()
        note_folder = posixpath.dirname(note_rel)
        if setting in ("", "/"):
            return ""
        if setting == "./":
            return note_folder
        if setting.startswith("./"):
            return clean_folder(posixpath.join(note_folder, setting[2:]))
        return clean_folder(setting)

    @property
    def link_style(self) -> Dict[str, Any]:
        app = self.app
        return {
            "markdown": bool(app.get("useMarkdownLinks")),
            "format": str(app.get("newLinkFormat") or "shortest"),
        }

    # ----- daily and periodic notes -----

    def periodic(self, period: str) -> Dict[str, Any]:
        """{folder, format, template, source} for a period ("daily",
        "weekly", "monthly", "quarterly", "yearly"). The Periodic Notes
        plugin wins when it is on and the period is enabled there; daily
        notes otherwise come from the core Daily notes plugin."""
        defaults = {
            "daily": "YYYY-MM-DD",
            "weekly": "gggg-[W]ww",
            "monthly": "YYYY-MM",
            "quarterly": "YYYY-[Q]Q",
            "yearly": "YYYY",
        }
        if "periodic-notes" in self.community_plugins:
            cfg = self.plugin_data("periodic-notes").get(period)
            if isinstance(cfg, dict) and cfg.get("enabled"):
                return {
                    "folder": clean_folder(cfg.get("folder") or ""),
                    "format": str(cfg.get("format") or defaults[period]),
                    "template": str(cfg.get("template") or ""),
                    "source": "Periodic Notes plugin",
                }
        if period == "daily":
            cfg = self._obj("daily-notes.json")
            return {
                "folder": clean_folder(cfg.get("folder") or ""),
                "format": str(cfg.get("format") or defaults["daily"]),
                "template": str(cfg.get("template") or ""),
                "source": "Daily notes plugin",
            }
        return {
            "folder": "",
            "format": defaults[period],
            "template": "",
            "source": "default",
        }

    @property
    def templates(self) -> Dict[str, str]:
        cfg = self._obj("templates.json")
        return {
            "folder": clean_folder(cfg.get("folder") or ""),
            "date_format": str(cfg.get("dateFormat") or "YYYY-MM-DD"),
            "time_format": str(cfg.get("timeFormat") or "HH:mm"),
        }


# ════════════════════════════════════════════════════════════════════════
# Paths
# ════════════════════════════════════════════════════════════════════════


def clean_folder(folder: Any) -> str:
    text = str(folder or "").replace("\\", "/").strip().strip("/")
    return posixpath.normpath(text) if text and text != "." else ""


def normalize_rel(path: Any) -> Optional[str]:
    """A vault-relative path with forward slashes, or None if it leaves the
    vault (``..``) or is absolute."""
    text = str(path or "").replace("\\", "/").strip()
    if not text or text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return None
    norm = posixpath.normpath(text)
    if norm in (".", "") or norm == ".." or norm.startswith("../"):
        return None
    return norm


def has_hidden_part(rel: str) -> bool:
    return any(part.startswith(".") for part in rel.split("/"))


def split_ext(rel: str) -> tuple:
    name = posixpath.basename(rel)
    if "." in name[1:]:
        stem, ext = name.rsplit(".", 1)
        return stem, ext.lower()
    return name, ""


def bad_name(name: str) -> Optional[str]:
    found = sorted({ch for ch in name if ch in BAD_NAME_CHARS})
    if found:
        return (
            f"Note names can't contain {' '.join(found)} (Obsidian refuses "
            "these characters, and links to such a note would break)."
        )
    if not name.strip() or name.strip() in (".", ".."):
        return "The name is empty."
    if name.startswith("."):
        return "Names starting with a dot are hidden from Obsidian."
    return None


# ════════════════════════════════════════════════════════════════════════
# The file index and link resolution
# ════════════════════════════════════════════════════════════════════════


@dataclass
class FileEntry:
    rel: str
    size: int
    mtime: float
    mtime_ns: int
    ctime: float

    @property
    def name(self) -> str:
        return posixpath.basename(self.rel)

    @property
    def folder(self) -> str:
        return posixpath.dirname(self.rel)

    @property
    def ext(self) -> str:
        return split_ext(self.rel)[1]

    @property
    def stem(self) -> str:
        return split_ext(self.rel)[0]

    @property
    def is_note(self) -> bool:
        return self.ext == NOTE_EXT


def _created(stat: os.stat_result) -> float:
    return float(getattr(stat, "st_birthtime", 0) or stat.st_ctime)


def walk_files(root: Path, folder: str = "") -> List[FileEntry]:
    """Every visible file under ``folder`` (dot-names skipped)."""
    base = root / folder if folder else root
    out: List[FileEntry] = []
    root_str = str(root)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = os.path.relpath(dirpath, root_str).replace("\\", "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = f"{rel_dir}/{name}" if rel_dir else name
            out.append(
                FileEntry(
                    rel=rel,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    mtime_ns=st.st_mtime_ns,
                    ctime=_created(st),
                )
            )
    return out


def walk_folders(root: Path) -> List[str]:
    out: List[str] = []
    root_str = str(root)
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = os.path.relpath(dirpath, root_str).replace("\\", "/")
        if rel_dir != ".":
            out.append(rel_dir)
    return out


class VaultIndex:
    def __init__(self, entries: Iterable[FileEntry]) -> None:
        self.entries: List[FileEntry] = list(entries)
        self.by_path: Dict[str, FileEntry] = {e.rel.lower(): e for e in self.entries}
        self.by_name: Dict[str, List[FileEntry]] = {}
        for e in self.entries:
            self.by_name.setdefault(e.name.lower(), []).append(e)
        self.exts = {e.ext for e in self.entries}

    @property
    def notes(self) -> List[FileEntry]:
        return [e for e in self.entries if e.is_note]

    def get(self, rel: str) -> Optional[FileEntry]:
        return self.by_path.get(rel.lower())

    def _variants(self, linkpath: str) -> List[str]:
        _, ext = split_ext(linkpath)
        if ext and ext in self.exts:
            return [linkpath, f"{linkpath}.{NOTE_EXT}"]
        return [f"{linkpath}.{NOTE_EXT}", linkpath]

    def resolve(self, linkpath: str, source: Optional[str] = None) -> Optional[str]:
        """The file a link points to, as Obsidian resolves it."""
        lp = linkpath.replace("\\", "/").strip()
        if not lp:
            return source
        explicit_relative = lp.startswith(("./", "../"))
        lp_abs = lp.lstrip("/")
        source_dir = posixpath.dirname(source) if source else ""
        for variant in self._variants(lp_abs):
            if not explicit_relative:
                hit = self.get(posixpath.normpath(variant))
                if hit:
                    return hit.rel
            if source is not None:
                joined = posixpath.normpath(posixpath.join(source_dir, variant))
                if not joined.startswith(".."):
                    hit = self.get(joined)
                    if hit:
                        return hit.rel
        for variant in self._variants(lp_abs):
            clean = posixpath.normpath(variant).lstrip("./").lower()
            name = posixpath.basename(clean)
            candidates = [
                e
                for e in self.by_name.get(name, [])
                if e.rel.lower() == clean or e.rel.lower().endswith("/" + clean)
            ]
            if candidates:
                candidates.sort(
                    key=lambda e: (e.folder != source_dir, len(e.rel), e.rel.lower())
                )
                return candidates[0].rel
        return None

    def matches(self, linkpath: str) -> List[str]:
        """Every file a bare name could mean (for ambiguity reports)."""
        lp = linkpath.replace("\\", "/").strip().lstrip("/")
        out: List[str] = []
        for variant in self._variants(lp):
            clean = posixpath.normpath(variant).lower()
            for e in self.by_name.get(posixpath.basename(clean), []):
                if (
                    e.rel.lower() == clean or e.rel.lower().endswith("/" + clean)
                ) and e.rel not in out:
                    out.append(e.rel)
        return out

    def shortest_link(self, rel: str) -> str:
        """``[[...]]`` text for a file: its name when unique, else its path
        (``.md`` dropped, other extensions kept)."""
        stem, ext = split_ext(rel)
        name = posixpath.basename(rel)
        same = self.by_name.get(name.lower(), [])
        unique = len([e for e in same if e.rel.lower() != rel.lower()]) == 0
        if unique:
            return stem if ext == NOTE_EXT else name
        return rel[: -(len(NOTE_EXT) + 1)] if ext == NOTE_EXT else rel


def relative_path(from_note: str, to_rel: str) -> str:
    rel = posixpath.relpath(to_rel, posixpath.dirname(from_note) or ".")
    return rel
