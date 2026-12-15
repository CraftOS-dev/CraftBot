"""Vault plumbing shared by every Obsidian operation.

- Reads keep a small cache keyed by modification time and size.
- Writes are atomic (temporary dot-file in the same folder, then replace),
  keep the file's line endings and BOM, and are remembered so the listener
  can leave the agent's own edits out.
- ``resolve`` turns what the agent says (a path, a note name, a
  ``[[link]]``, an absolute path or an ``obsidian://`` URL) into one file,
  and refuses to guess when a name matches several files.
- ``relocate`` moves or renames files and folders and rewrites every link
  that pointed at them, as Obsidian does with "Automatically update
  internal links" on.
- Deleting moves files into the vault's ``.trash`` folder (Obsidian's own
  trash location) with a small log, so they can be listed and restored.
"""

from __future__ import annotations

import codecs
import difflib
import functools
import json
import os
import posixpath
import re
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .markdown import (
    Link,
    find_section,
    render_link,
    scan_links,
    split_frontmatter,
)
from .vault import (
    NOTE_EXT,
    TRASH_DIR,
    VaultIndex,
    VaultSettings,
    bad_name,
    has_hidden_part,
    iso_time,
    normalize_rel,
    relative_path,
    split_ext,
    walk_files,
)

CACHE_LIMIT = 4000
OWN_WRITES_LIMIT = 2000
TRASH_LOG = ".craftbot-trash-log.json"
_LIST_LINE = re.compile(r"^\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s")
_HEADING_LINE = re.compile(r"^#{1,6}\s")
_OS_BAD = set('<>:"|?*')


def ok(result: Any) -> Dict[str, Any]:
    return {"ok": True, "result": result}


def err(message: str, **details: Any) -> Dict[str, Any]:
    return {"error": message, "details": details} if details else {"error": message}


class VaultError(Exception):
    """An operation-level failure carrying its error envelope."""

    def __init__(self, envelope: Dict[str, Any]) -> None:
        super().__init__(envelope.get("error", ""))
        self.envelope = envelope


def vault_op(fn: Callable[..., Dict[str, Any]]) -> Callable[..., Dict[str, Any]]:
    """Check the vault is there, and turn failures into error envelopes."""

    @functools.wraps(fn)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        try:
            self._check()
            return fn(self, *args, **kwargs)
        except VaultError as exc:
            return exc.envelope
        except PermissionError as exc:
            return err(
                f"No permission to change {exc.filename or 'a file'}. If it is "
                "open in another program, close it and try again."
            )
        except OSError as exc:
            return err(f"File error: {exc}")

    return wrapper


def _is_list(line: str) -> bool:
    return bool(_LIST_LINE.match(line))


def _needs_gap(prev: str, nxt: str) -> bool:
    """Blank line between blocks, except list after list or after a heading."""
    if not prev.strip() or not nxt.strip():
        return False
    if _HEADING_LINE.match(prev):
        return False
    return not (_is_list(prev) and _is_list(nxt))


def note_summary(entry: Any) -> Dict[str, Any]:
    return {
        "path": entry.rel,
        "name": entry.stem if entry.ext == NOTE_EXT else entry.name,
        "folder": entry.folder,
        "modified": iso_time(entry.mtime),
        "created": iso_time(entry.ctime),
        "size": entry.size,
    }


class VaultCore:
    """File access for one vault. Subclasses add the operations."""

    def _init_core(self) -> None:
        self._lock = threading.RLock()
        self._text_cache: Dict[str, Tuple[int, int, str]] = {}
        self.own_writes: Dict[str, int] = {}

    # ----- binding -----

    @property
    def root(self) -> Path:
        return Path(self._cred.vault_path) if self._cred else Path()

    @property
    def vault_name(self) -> str:
        return (self._cred.vault_name if self._cred else "") or self.root.name

    @property
    def settings(self) -> VaultSettings:
        return VaultSettings(self.root)

    def _check(self) -> None:
        if not self._cred or not self._cred.vault_path:
            raise VaultError(err("No Obsidian vault is connected."))
        if not self.root.is_dir():
            raise VaultError(
                err(
                    f"The vault folder {self.root} no longer exists. If the vault "
                    "was moved or renamed, connect it again in Settings > "
                    "Integrations > Obsidian."
                )
            )

    # ----- files -----

    def abs_path(self, rel: str) -> Path:
        return self.root.joinpath(*rel.split("/"))

    def index(self) -> VaultIndex:
        return VaultIndex(walk_files(self.root))

    def read_text(self, rel: str) -> str:
        path = self.abs_path(rel)
        st = path.stat()
        key = rel.lower()
        with self._lock:
            cached = self._text_cache.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("﻿"):
            text = text[1:]
        text = text.replace("\r\n", "\n")
        with self._lock:
            if len(self._text_cache) >= CACHE_LIMIT:
                self._text_cache.pop(next(iter(self._text_cache)))
            self._text_cache[key] = (st.st_mtime_ns, st.st_size, text)
        return text

    def remember_write(self, rel: str) -> None:
        try:
            mtime = self.abs_path(rel).stat().st_mtime_ns
        except OSError:
            return
        with self._lock:
            if len(self.own_writes) >= OWN_WRITES_LIMIT:
                self.own_writes.pop(next(iter(self.own_writes)))
            self.own_writes[rel.lower()] = mtime
            self._text_cache.pop(rel.lower(), None)

    def write_text(self, rel: str, text: str, *, new: bool = False) -> None:
        path = self.abs_path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        crlf = bom = False
        if path.exists():
            if new:
                raise VaultError(err(f"{rel} already exists.", path=rel))
            head = path.read_bytes()
            crlf = b"\r\n" in head
            bom = head.startswith(codecs.BOM_UTF8)
        data = text.replace("\r\n", "\n")
        if crlf:
            data = data.replace("\n", "\r\n")
        payload = (codecs.BOM_UTF8 if bom else b"") + data.encode("utf-8")
        tmp = path.parent / f".{path.name}.{os.getpid()}.craftbot-tmp"
        try:
            tmp.write_bytes(payload)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        self.remember_write(rel)

    # ----- naming -----

    def check_new_path(self, rel: str) -> None:
        if has_hidden_part(rel):
            raise VaultError(err("Names starting with a dot are hidden from Obsidian."))
        parts = rel.split("/")
        for folder in parts[:-1]:
            bad = sorted(_OS_BAD & set(folder))
            if bad:
                raise VaultError(err(f"Folder names can't contain {' '.join(bad)}."))
        problem = bad_name(split_ext(parts[-1])[0])
        if problem:
            raise VaultError(err(problem))

    def unique_path(
        self, rel: str, index: Optional[VaultIndex] = None, vault_wide: bool = False
    ) -> str:
        """``name.ext``, else ``name 1.ext``, ``name 2.ext`` ... (Obsidian's
        own scheme for duplicate names). ``vault_wide`` also avoids names
        used in other folders, so no existing ``[[name]]`` link changes
        meaning."""
        index = index or self.index()

        def free(candidate: str) -> bool:
            if index.get(candidate) or self.abs_path(candidate).exists():
                return False
            return not (
                vault_wide and index.by_name.get(posixpath.basename(candidate).lower())
            )

        if free(rel):
            return rel
        folder = posixpath.dirname(rel)
        stem, ext = split_ext(rel)
        n = 1
        while True:
            name = f"{stem} {n}" + (f".{ext}" if ext else "")
            candidate = f"{folder}/{name}" if folder else name
            if free(candidate):
                return candidate
            n += 1

    # ----- resolving what the agent means -----

    def resolve(
        self,
        ref: Any,
        *,
        index: Optional[VaultIndex] = None,
        exts: Tuple[str, ...] = (NOTE_EXT,),
        what: str = "note",
    ) -> str:
        """One existing file for ``ref`` (path, name, [[link]], absolute
        path or obsidian:// URL), or a VaultError explaining why not."""
        text = str(ref or "").strip()
        if not text:
            raise VaultError(
                err(
                    f"Say which {what}: a path like Projects/Plan.md, a name, "
                    "or a [[link]]."
                )
            )
        if text.lower().startswith("obsidian://"):
            query = parse_qs(urlparse(text).query)
            text = (query.get("path") or query.get("file") or [""])[0]
        m = re.fullmatch(r"!?\[\[([^\]]+)\]\]", text)
        if m:
            text = m.group(1).partition("|")[0].partition("#")[0]
        if os.path.isabs(text) or re.match(r"^[A-Za-z]:[\\/]", text):
            try:
                rel = os.path.relpath(os.path.normpath(text), str(self.root))
            except ValueError:
                rel = ".."
            if rel.replace("\\", "/").startswith(".."):
                raise VaultError(err(f"{text} is outside the vault ({self.root})."))
            text = rel
        rel = normalize_rel(text.lstrip("/\\"))
        if rel is None:
            raise VaultError(err(f"{ref!r} is not a path inside the vault."))
        if has_hidden_part(rel):
            raise VaultError(err(f"{rel} is inside a hidden folder Obsidian ignores."))
        index = index or self.index()
        found = None
        # The name as given, then with each allowed extension (notes first).
        candidates = [rel] if split_ext(rel)[1] else []
        ordered = sorted(set(exts), key=lambda e: (e != NOTE_EXT, e))
        candidates += [f"{rel}.{ext}" for ext in ordered]
        for candidate in candidates:
            hit = index.get(candidate)
            if hit:
                found = hit.rel
                break
        if found is None:
            matches: List[str] = []
            for candidate in candidates:
                for match in index.matches(candidate):
                    if split_ext(match)[1] in exts and match not in matches:
                        matches.append(match)
            if len(matches) == 1:
                found = matches[0]
            elif len(matches) > 1:
                raise VaultError(
                    err(
                        f"{len(matches)} files are called {posixpath.basename(rel)}. "
                        "Say which one with its full path.",
                        matches=matches[:15],
                    )
                )
        if found is None:
            names = [e.stem for e in index.entries if e.ext in exts]
            close = difflib.get_close_matches(
                posixpath.basename(rel), names, n=5, cutoff=0.6
            )
            suggestions = [
                e.rel for e in index.entries if e.stem in close and e.ext in exts
            ][:5]
            raise VaultError(
                err(
                    f"No {what} called {rel} in the vault.",
                    **({"similar": suggestions} if suggestions else {}),
                )
            )
        if split_ext(found)[1] not in exts:
            raise VaultError(
                err(f"{found} is not a {what} (it is a .{split_ext(found)[1]} file).")
            )
        return found

    def new_note_path(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        folder: Optional[str] = None,
        ext: str = NOTE_EXT,
    ) -> str:
        """Where a new file goes: an explicit path, or a name in a folder
        (the vault's "Default location for new notes" when none given)."""
        if path:
            rel = normalize_rel(str(path).lstrip("/\\"))
            if rel is None:
                raise VaultError(err(f"{path!r} is not a path inside the vault."))
            stem, current = split_ext(rel)
            if current != ext:
                rel = f"{rel}.{ext}"
        elif name:
            clean = str(name).strip()
            if clean.lower().endswith(f".{ext}"):
                clean = clean[: -(len(ext) + 1)]
            problem = bad_name(clean)
            if problem:
                raise VaultError(err(problem))
            if folder is None:
                base = self.settings.new_note_folder
            elif str(folder).strip() in ("", "/", "\\"):
                base = ""
            else:
                base = normalize_rel(str(folder).strip().strip("/\\"))
                if base is None:
                    raise VaultError(
                        err(f"{folder!r} is not a folder inside the vault.")
                    )
            rel = f"{base}/{clean}.{ext}" if base else f"{clean}.{ext}"
        else:
            raise VaultError(err("Give the new file a name or a path."))
        self.check_new_path(rel)
        return rel

    # ----- editing helpers -----

    @staticmethod
    def insert(
        text: str,
        content: str,
        *,
        heading: Optional[str] = None,
        at: str = "end",
        create_heading: bool = True,
    ) -> Tuple[str, int, bool]:
        """(new text, 0-based line where ``content`` starts, heading created).

        ``at`` is "end" or "start" of the note body or of the heading's
        section. A blank line separates blocks, except a list item after a
        list item or anything right under a heading."""
        content = content.strip("\n")
        new_lines = content.split("\n") if content else [""]
        lines = text.split("\n")
        if heading:
            section = find_section(text, heading)
            if section is None:
                if not create_heading:
                    raise VaultError(err(f"No heading called {heading!r} in the note."))
                title = re.sub(r"^#+\s*", "", heading).strip()
                base = text.rstrip("\n")
                head_line = f"## {title}"
                block = [head_line] + new_lines
                if base:
                    out = base.split("\n") + [""] + block
                    start = len(base.split("\n")) + 2
                else:
                    out = block
                    start = 1
                return "\n".join(out) + "\n", start, True
            h, end = section
            if at == "start":
                pos = h.line + 1
            else:
                pos = end
                while pos - 1 > h.line and not lines[pos - 1].strip():
                    pos -= 1
        elif at == "start":
            _, _, pos = split_frontmatter(text)
            after = lines[pos:]
            gap_after = [""] if after and _needs_gap(new_lines[-1], after[0]) else []
            out = lines[:pos] + new_lines + gap_after + after
            return "\n".join(out), pos, False
        else:
            base = text.rstrip("\n")
            if not base:
                return content + "\n", 0, False
            base_lines = base.split("\n")
            gap = [""] if _needs_gap(base_lines[-1], new_lines[0]) else []
            out = base_lines + gap + new_lines
            return "\n".join(out) + "\n", len(base_lines) + len(gap), False
        before = lines[:pos]
        after = lines[pos:]
        gap_before = [""] if before and _needs_gap(before[-1], new_lines[0]) else []
        gap_after = [""] if after and _needs_gap(new_lines[-1], after[0]) else []
        out = before + gap_before + new_lines + gap_after + after
        return "\n".join(out), len(before) + len(gap_before), False

    # ----- moving with link updates -----

    def _new_linkpath(
        self,
        link: Link,
        old_target: str,
        new_target: str,
        source_after: str,
        before: VaultIndex,
        after: VaultIndex,
    ) -> str:
        written = link.linkpath.replace("\\", "/")
        had_ext = (
            bool(split_ext(written)[1])
            and split_ext(written)[1] == split_ext(old_target)[1]
        )
        new_ext = split_ext(new_target)[1]

        def strip_md(path: str) -> str:
            if new_ext == NOTE_EXT and not had_ext and path.lower().endswith(".md"):
                return path[:-3]
            return path

        if link.kind == "markdown":
            absolute = before.get(
                posixpath.normpath(written.lstrip("/"))
            ) or before.get(posixpath.normpath(written.lstrip("/")) + ".md")
            if absolute and not written.startswith(("./", "../")):
                return strip_md(new_target)
            return strip_md(relative_path(source_after, new_target))
        if written.startswith(("./", "../")):
            rel = relative_path(source_after, new_target)
            return strip_md(rel if rel.startswith("../") else f"./{rel}")
        if "/" not in written:
            short = after.shortest_link(new_target)
            if had_ext and new_ext == NOTE_EXT and not short.lower().endswith(".md"):
                short += ".md"
            return short
        return strip_md(new_target)

    def plan_link_updates(
        self, moves: Dict[str, str], before: VaultIndex
    ) -> Tuple[Dict[str, str], int]:
        """{path after the move: rewritten text} and the number of links."""
        lowered = {old.lower(): new for old, new in moves.items()}
        after = VaultIndex(
            [replace(e, rel=lowered.get(e.rel.lower(), e.rel)) for e in before.entries]
        )
        rewritten: Dict[str, str] = {}
        count = 0
        for entry in before.entries:
            if entry.ext not in (NOTE_EXT, "canvas"):
                continue
            source_after = lowered.get(entry.rel.lower(), entry.rel)
            moved_self = entry.rel.lower() in lowered
            try:
                text = self.read_text(entry.rel)
            except OSError:
                continue
            if entry.ext == "canvas":
                new_text, n = self._canvas_links(text, lowered)
                if n:
                    rewritten[source_after] = new_text
                    count += n
                continue
            links, _ = scan_links(text)
            edits: List[Tuple[int, int, str]] = []
            for link in links:
                if not link.linkpath:
                    continue
                target = before.resolve(link.linkpath, entry.rel)
                if target is None:
                    continue
                target_moved = target.lower() in lowered
                if not target_moved and not moved_self:
                    continue
                new_target = lowered.get(target.lower(), target)
                still_resolves = (
                    after.resolve(link.linkpath, source_after) == new_target
                )
                if still_resolves and not link.linkpath.startswith(("./", "../")):
                    continue
                new_lp = self._new_linkpath(
                    link, target, new_target, source_after, before, after
                )
                if new_lp == link.linkpath:
                    continue
                edits.append((link.start, link.end, render_link(link, new_lp)))
            if edits:
                for start, end, replacement in sorted(edits, reverse=True):
                    text = text[:start] + replacement + text[end:]
                rewritten[source_after] = text
                count += len(edits)
        return rewritten, count

    @staticmethod
    def _canvas_links(text: str, lowered: Dict[str, str]) -> Tuple[str, int]:
        try:
            data = json.loads(text)
        except ValueError:
            return text, 0
        n = 0
        for node in data.get("nodes") or [] if isinstance(data, dict) else []:
            if isinstance(node, dict) and node.get("type") == "file":
                new = lowered.get(str(node.get("file") or "").lower())
                if new:
                    node["file"] = new
                    n += 1
        if not n:
            return text, 0
        return json.dumps(data, indent="\t", ensure_ascii=False), n

    def relocate(
        self,
        fs_moves: List[Tuple[str, str]],
        file_moves: Dict[str, str],
        *,
        update_links: bool = True,
    ) -> Dict[str, Any]:
        """Rename ``fs_moves`` (files or folders) on disk; ``file_moves``
        maps every affected file, for the link rewrite."""
        before = self.index()
        rewritten, count = (
            self.plan_link_updates(file_moves, before) if update_links else ({}, 0)
        )
        for old, new in fs_moves:
            src, dst = self.abs_path(old), self.abs_path(new)
            same_file = old.lower() == new.lower()
            if dst.exists() and not same_file:
                raise VaultError(err(f"{new} already exists.", path=new))
            dst.parent.mkdir(parents=True, exist_ok=True)
            if same_file:
                tmp = src.with_name(f".{src.name}.craftbot-rename")
                os.rename(src, tmp)
                os.rename(tmp, dst)
            else:
                os.rename(src, dst)
        for old, new in file_moves.items():
            with self._lock:
                self._text_cache.pop(old.lower(), None)
            self.remember_write(new)
        for rel, text in rewritten.items():
            self.write_text(rel, text)
        return {
            "moved": [{"from": old, "to": new} for old, new in fs_moves],
            "links_updated": count,
            "notes_updated": sorted(rewritten),
        }

    # ----- trash -----

    def _trash_log(self) -> Dict[str, Any]:
        try:
            data = json.loads(
                (self.root / TRASH_DIR / TRASH_LOG).read_text(encoding="utf-8")
            )
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_trash_log(self, log: Dict[str, Any]) -> None:
        path = self.root / TRASH_DIR / TRASH_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(log, indent=1, ensure_ascii=False), encoding="utf-8")

    def to_trash(self, rel: str) -> str:
        """Move a file or folder into ``.trash`` keeping its folders;
        returns its path in the trash (relative to the vault)."""
        target = f"{TRASH_DIR}/{rel}"
        dst = self.abs_path(target)
        if dst.exists():
            stem, ext = split_ext(rel) if self.abs_path(rel).is_file() else (rel, "")
            folder = posixpath.dirname(rel)
            base = posixpath.basename(stem)
            n = 1
            while True:
                name = f"{base} {n}" + (f".{ext}" if ext else "")
                target = (
                    f"{TRASH_DIR}/{folder}/{name}" if folder else f"{TRASH_DIR}/{name}"
                )
                if not self.abs_path(target).exists():
                    break
                n += 1
            dst = self.abs_path(target)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.abs_path(rel)), str(dst))
        log = self._trash_log()
        log[target] = {"original": rel, "deleted": time.time()}
        self._save_trash_log(log)
        with self._lock:
            self._text_cache.pop(rel.lower(), None)
        return target
