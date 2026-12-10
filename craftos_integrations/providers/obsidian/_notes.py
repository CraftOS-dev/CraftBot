"""Notes, search, links, properties and tags."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Pattern, Tuple

from ._core import VaultError, err, note_summary, ok, vault_op
from .markdown import (
    TAG_CHARS,
    compose,
    edit_properties,
    find_section,
    mask_code,
    mask_frontmatter,
    normalize_tag,
    note_properties,
    parse_properties,
    property_tags,
    scan_headings,
    scan_inline_tags,
    scan_links,
    scan_tasks,
    split_frontmatter,
    tag_matches,
    valid_tag,
)
from .vault import NOTE_EXT, TRASH_DIR, clean_folder, iso_time, normalize_rel, split_ext

DEFAULT_MAX_CHARS = 40_000
_TEMPLATER = re.compile(r"<%[\s\S]*?%>")


def _in_folder(rel: str, folder: str) -> bool:
    return (
        not folder
        or rel.lower() == folder.lower()
        or rel.lower().startswith(folder.lower() + "/")
    )


def _clip(text: str, limit: int) -> Tuple[str, bool]:
    if limit and len(text) > limit:
        return text[:limit], True
    return text, False


def parse_when(value: Any) -> Optional[datetime]:
    """today / yesterday / tomorrow / YYYY-MM-DD / ISO date-time."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if text == "today":
        return midnight
    if text == "yesterday":
        return midnight - timedelta(days=1)
    if text == "tomorrow":
        return midnight + timedelta(days=1)
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise VaultError(
            err(
                f"{value!r} is not a date. Use YYYY-MM-DD, today, yesterday or tomorrow."
            )
        )
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


def note_tags(text: str, properties: Optional[Dict[str, Any]] = None) -> List[str]:
    props = properties if properties is not None else note_properties(text)[0]
    tags = property_tags(props)
    seen = {t.lower() for t in tags}
    for hit in scan_inline_tags(text):
        if hit.tag.lower() not in seen:
            seen.add(hit.tag.lower())
            tags.append(hit.tag)
    return tags


def _check_tag(tag: Any) -> str:
    clean = normalize_tag(tag)
    if not clean or not re.fullmatch(TAG_CHARS, clean) or not valid_tag(clean):
        raise VaultError(
            err(
                f"{tag!r} is not a valid tag. Tags use letters, numbers, _ - and / "
                "(for nesting), no spaces, and need at least one non-digit."
            )
        )
    return clean


# ════════════════════════════════════════════════════════════════════════
# Search query parsing (a subset of Obsidian's search syntax)
# ════════════════════════════════════════════════════════════════════════

_OPS = (
    "task-todo",
    "task-done",
    "content",
    "section",
    "path",
    "file",
    "line",
    "task",
    "tag",
)


@dataclass
class _Term:
    neg: bool
    op: str  # "" (plain), path, file, tag, content, line, task, task-todo, task-done, property
    value: str = ""
    regex: Optional[Pattern] = None
    words: List[str] = field(default_factory=list)  # line:(a b)
    prop: Optional[str] = None
    prop_value: Optional[str] = None


def _split_words(text: str) -> List[str]:
    return [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', text)]


def parse_query(query: str, match_case: bool) -> List[List[_Term]]:
    flags = 0 if match_case else re.I
    groups: List[List[_Term]] = [[]]
    i, n = 0, len(query)
    while i < n:
        if query[i].isspace():
            i += 1
            continue
        if query.startswith("OR", i) and (i + 2 == n or query[i + 2].isspace()):
            if groups[-1]:
                groups.append([])
            i += 2
            continue
        neg = query[i] == "-" and i + 1 < n and not query[i + 1].isspace()
        if neg:
            i += 1
        if query[i] == "[":
            j = query.find("]", i)
            j = n if j == -1 else j
            name, sep, val = query[i + 1 : j].partition(":")
            groups[-1].append(
                _Term(
                    neg,
                    "property",
                    prop=name.strip(),
                    prop_value=val.strip().strip('"') if sep else None,
                )
            )
            i = j + 1
            continue
        op = ""
        for candidate in _OPS:
            if query.startswith(candidate + ":", i):
                op = candidate
                i += len(candidate) + 1
                break
        value, regex, words = "", None, []
        if i < n and query[i] == '"':
            j = query.find('"', i + 1)
            j = n if j == -1 else j
            value = query[i + 1 : j]
            i = j + 1
        elif i < n and query[i] == "(":
            j = query.find(")", i + 1)
            j = n if j == -1 else j
            words = _split_words(query[i + 1 : j])
            value = " ".join(words)
            i = j + 1
        elif i < n and query[i] == "/":
            j = i + 1
            while j < n and (query[j] != "/" or query[j - 1] == "\\"):
                j += 1
            try:
                regex = re.compile(query[i + 1 : j], flags)
            except re.error as exc:
                raise VaultError(
                    err(f"Bad regular expression /{query[i + 1 : j]}/: {exc}")
                )
            value = query[i + 1 : j]
            i = j + 1
        else:
            j = i
            while j < n and not query[j].isspace():
                j += 1
            value = query[i:j]
            i = j
        if op == "tag":
            value = normalize_tag(value)
        if op in ("line", "section") and not words:
            words = [value]
        groups[-1].append(_Term(neg, op, value, regex, words))
    return [g for g in groups if g]


# ════════════════════════════════════════════════════════════════════════
# Property matching
# ════════════════════════════════════════════════════════════════════════


def _norm_value(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        m = re.fullmatch(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]", text)
        if m:
            text = m.group(1)
        return text.casefold()
    return value


def _as_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _equals(actual: Any, expected: Any) -> bool:
    if isinstance(actual, list):
        return any(_equals(a, expected) for a in actual)
    if isinstance(expected, bool) or isinstance(actual, bool):
        return str(actual).lower() == str(expected).lower()
    a, e = _as_number(actual), _as_number(expected)
    if a is not None and e is not None:
        return a == e
    return _norm_value(actual) == _norm_value(expected)


def _compare(actual: Any, other: Any) -> Optional[int]:
    a, b = _as_number(actual), _as_number(other)
    if a is not None and b is not None:
        return (a > b) - (a < b)
    if actual is None:
        return None
    sa, sb = str(actual), str(other)
    return (sa > sb) - (sa < sb)


def property_matches(actual: Any, condition: Any) -> bool:
    empty = actual is None or actual == "" or actual == []
    if condition is None:
        return empty
    if isinstance(condition, list):
        return any(_equals(actual, c) for c in condition)
    if not isinstance(condition, dict):
        return not empty and _equals(actual, condition)
    for op, value in condition.items():
        op = str(op).lower()
        if op == "exists":
            if bool(value) == empty:
                return False
        elif op in ("equals", "eq", "is"):
            if empty or not _equals(actual, value):
                return False
        elif op in ("not", "ne", "not_equals"):
            if not empty and _equals(actual, value):
                return False
        elif op == "in":
            if empty or not any(_equals(actual, v) for v in (value or [])):
                return False
        elif op == "contains":
            items = actual if isinstance(actual, list) else [actual]
            if empty or not any(
                str(value).casefold() in str(x).casefold() for x in items
            ):
                return False
        elif op in ("gt", "gte", "lt", "lte", "before", "after"):
            if empty:
                return False
            c = _compare(actual, value)
            if c is None:
                return False
            if op in ("gt", "after") and not c > 0:
                return False
            if op == "gte" and not c >= 0:
                return False
            if op in ("lt", "before") and not c < 0:
                return False
            if op == "lte" and not c <= 0:
                return False
        else:
            raise VaultError(
                err(
                    f"Unknown condition {op!r}. Use exists, equals, not, in, "
                    "contains, gt, gte, lt or lte."
                )
            )
    return True


def infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "checkbox"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "date"
    if isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}.*", value
    ):
        return "datetime"
    return "text"


def coerce_property(value: Any, kind: Optional[str]) -> Any:
    """Shape a value to the vault's declared property type (types.json)."""
    if kind in ("multitext", "tags", "aliases"):
        if isinstance(value, list):
            items = value
        elif value in (None, ""):
            items = []
        else:
            items = [value]
        if kind == "tags":
            items = [normalize_tag(t) for t in items]
        return items
    if kind == "number" and isinstance(value, str):
        num = _as_number(value)
        if num is not None:
            return int(num) if num.is_integer() and "." not in value else num
    if kind == "checkbox" and isinstance(value, str):
        if value.strip().lower() in ("true", "yes", "1", "checked"):
            return True
        if value.strip().lower() in ("false", "no", "0", "unchecked", ""):
            return False
    return value


# ════════════════════════════════════════════════════════════════════════
# The operations
# ════════════════════════════════════════════════════════════════════════


class NotesMixin:
    # ----- helpers -----

    def _notes(self, folder: Optional[str] = None, index: Any = None) -> List[Any]:
        index = index or self.index()
        base = clean_folder(folder)
        return [e for e in index.notes if _in_folder(e.rel, base)]

    def _templater_warning(self, text: str) -> List[str]:
        if _TEMPLATER.search(text):
            return [
                "The template has Templater commands (<% %>); they only run inside "
                "Obsidian, so they were left as written."
            ]
        return []

    # ----- notes -----

    @vault_op
    def list_notes(
        self,
        folder: Optional[str] = None,
        recursive: bool = True,
        sort: str = "modified",
        descending: bool = True,
        limit: int = 50,
        offset: int = 0,
        name_contains: Optional[str] = None,
        include_other_files: bool = False,
    ) -> Dict[str, Any]:
        index = self.index()
        base = clean_folder(folder)
        if base and not self.abs_path(base).is_dir():
            raise VaultError(err(f"No folder called {base} in the vault."))
        entries = [
            e
            for e in index.entries
            if (include_other_files or e.is_note)
            and _in_folder(e.rel, base)
            and (recursive or e.folder.lower() == base.lower())
            and (not name_contains or str(name_contains).lower() in e.name.lower())
        ]
        keys = {
            "modified": lambda e: e.mtime,
            "created": lambda e: e.ctime,
            "name": lambda e: e.name.lower(),
            "size": lambda e: e.size,
            "path": lambda e: e.rel.lower(),
        }
        if sort not in keys:
            raise VaultError(err("sort is one of modified, created, name, size, path."))
        entries.sort(key=keys[sort], reverse=bool(descending))
        limit = max(1, min(int(limit or 50), 500))
        offset = max(0, int(offset or 0))
        page = entries[offset : offset + limit]
        result = {
            "notes": [note_summary(e) for e in page],
            "total": len(entries),
        }
        if offset + limit < len(entries):
            result["next_offset"] = offset + limit
        return ok(result)

    @vault_op
    def read_note(
        self,
        note: str,
        section: Optional[str] = None,
        from_line: Optional[int] = None,
        to_line: Optional[int] = None,
        max_chars: int = DEFAULT_MAX_CHARS,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(note, index=index)
        entry = index.get(rel)
        text = self.read_text(rel)
        props, prop_error = note_properties(text)
        _, body, body_start = split_frontmatter(text)
        lines = text.split("\n")
        content, first = body, body_start + 1
        if section:
            found = find_section(text, section)
            if not found:
                headings = [h.text for h in scan_headings(text)]
                raise VaultError(
                    err(
                        f"No heading called {section!r} in {rel}.",
                        headings=headings[:40],
                    )
                )
            h, end = found
            content, first = "\n".join(lines[h.line : end]), h.line + 1
        elif from_line or to_line:
            start = max(1, int(from_line or 1))
            stop = min(len(lines), int(to_line or len(lines)))
            content, first = "\n".join(lines[start - 1 : stop]), start
        content, truncated = _clip(content, int(max_chars or DEFAULT_MAX_CHARS))
        links, _ = scan_links(text)
        out_links: List[Dict[str, Any]] = []
        seen = set()
        for link in links:
            if not link.linkpath or link.linkpath.lower() in seen:
                continue
            seen.add(link.linkpath.lower())
            out_links.append(
                {"link": link.linkpath, "path": index.resolve(link.linkpath, rel)}
            )
        result: Dict[str, Any] = {
            **note_summary(entry),
            "link": f"[[{index.shortest_link(rel)}]]",
            "properties": props,
            "tags": note_tags(text, props),
            "headings": [
                {"level": h.level, "text": h.text, "line": h.line + 1}
                for h in scan_headings(text)
            ],
            "links": out_links[:200],
            "content": content,
            "content_starts_at_line": first,
            "total_lines": len(lines),
        }
        if truncated:
            result["truncated"] = True
            result["hint"] = "Read the rest with from_line/to_line or section."
        if prop_error:
            result["properties_error"] = prop_error
        return ok(result)

    @vault_op
    def create_note(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        folder: Optional[str] = None,
        content: str = "",
        properties: Optional[Dict[str, Any]] = None,
        template: Optional[str] = None,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.new_note_path(path=path, name=name, folder=folder)
        existing = index.get(rel)
        if existing and not overwrite:
            raise VaultError(
                err(
                    f"A note already exists at {existing.rel}. Pick another name, "
                    "edit that note, or set overwrite.",
                    path=existing.rel,
                )
            )
        warnings: List[str] = []
        text = content or ""
        if template:
            tpl_text, warnings = self._template_text(
                template, split_ext(rel)[0], index=index
            )
            tpl_fm, tpl_body, _ = split_frontmatter(tpl_text)
            own_fm, own_body, _ = split_frontmatter(text)
            body = tpl_body
            if own_body.strip():
                body = (
                    tpl_body.rstrip("\n") + "\n\n" if tpl_body.strip() else ""
                ) + own_body
            text = compose(tpl_fm, body)
            if own_fm:
                own_props, _ = parse_properties(own_fm)
                text = edit_properties(text, updates=own_props)
        if properties:
            text = edit_properties(text, updates=self._typed(properties))
        self.write_text(rel, text, new=not existing)
        after = self.index()
        result: Dict[str, Any] = {
            "path": rel,
            "link": f"[[{after.shortest_link(rel)}]]",
            "created": not existing,
        }
        if existing:
            result["overwritten"] = True
        if warnings:
            result["warnings"] = warnings
        return ok(result)

    def _typed(self, properties: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(properties, dict):
            raise VaultError(err("properties is an object of name: value pairs."))
        types = self.settings.property_types
        lowered = {k.lower(): v for k, v in types.items()}
        out = {}
        for key, value in properties.items():
            kind = lowered.get(str(key).lower())
            if str(key).lower() == "tags":
                kind = "tags"
            elif str(key).lower() == "aliases":
                kind = "aliases"
            out[str(key)] = coerce_property(value, kind)
        return out

    @vault_op
    def update_note(
        self, note: str, content: str, properties: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        rel = self.resolve(note)
        old = self.read_text(rel)
        old_fm, _, _ = split_frontmatter(old)
        new_fm, new_body, _ = split_frontmatter(content or "")
        text = compose(new_fm if new_fm is not None else old_fm, new_body)
        if properties:
            text = edit_properties(text, updates=self._typed(properties))
        self.write_text(rel, text)
        return ok({"path": rel, "updated": True, "total_lines": len(text.split("\n"))})

    @vault_op
    def append_to_note(
        self, note: str, content: str, heading: Optional[str] = None
    ) -> Dict[str, Any]:
        rel = self.resolve(note)
        if not str(content or "").strip():
            raise VaultError(err("Nothing to add: content is empty."))
        text, line, created = self.insert(self.read_text(rel), content, heading=heading)
        self.write_text(rel, text)
        result = {"path": rel, "added_at_line": line + 1}
        if created:
            result["heading_created"] = heading
        return ok(result)

    @vault_op
    def prepend_to_note(
        self, note: str, content: str, heading: Optional[str] = None
    ) -> Dict[str, Any]:
        rel = self.resolve(note)
        if not str(content or "").strip():
            raise VaultError(err("Nothing to add: content is empty."))
        text, line, created = self.insert(
            self.read_text(rel), content, heading=heading, at="start"
        )
        self.write_text(rel, text)
        result = {"path": rel, "added_at_line": line + 1}
        if created:
            result["heading_created"] = heading
        return ok(result)

    @vault_op
    def edit_note(
        self, note: str, old_text: str, new_text: str, replace_all: bool = False
    ) -> Dict[str, Any]:
        rel = self.resolve(note)
        text = self.read_text(rel)
        old = str(old_text or "").replace("\r\n", "\n")
        if not old:
            raise VaultError(err("old_text is empty: give the exact text to replace."))
        count = text.count(old)
        if count == 0:
            stripped = old.strip()
            hint = {}
            if stripped and stripped in text:
                hint["hint"] = (
                    "The text is there with different spacing or line breaks; copy it exactly."
                )
            raise VaultError(err(f"That text is not in {rel}.", **hint))
        if count > 1 and not replace_all:
            raise VaultError(
                err(
                    f"That text appears {count} times in {rel}. Include more of the "
                    "surrounding text so it is unique, or set replace_all."
                )
            )
        new = str(new_text or "").replace("\r\n", "\n")
        text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        self.write_text(rel, text)
        return ok({"path": rel, "replacements": count if replace_all else 1})

    @vault_op
    def replace_section(
        self, note: str, heading: str, content: str, keep_heading: bool = True
    ) -> Dict[str, Any]:
        rel = self.resolve(note)
        text = self.read_text(rel)
        found = find_section(text, heading)
        if not found:
            headings = [h.text for h in scan_headings(text)]
            raise VaultError(
                err(f"No heading called {heading!r} in {rel}.", headings=headings[:40])
            )
        h, end = found
        lines = text.split("\n")
        body = str(content or "").strip("\n")
        trailing = []
        k = end
        while k - 1 > h.line and not lines[k - 1].strip():
            trailing.append("")
            k -= 1
        new_section = ([lines[h.line]] if keep_heading else []) + (
            body.split("\n") if body else []
        )
        if end < len(lines) and not trailing and new_section:
            trailing = [""]
        out = lines[: h.line] + new_section + trailing + lines[end:]
        self.write_text(rel, "\n".join(out))
        return ok({"path": rel, "section": h.text, "replaced_lines": end - h.line})

    @vault_op
    def rename_note(
        self, note: str, new_name: str, update_links: bool = True
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(
            note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
        )
        stem, ext = split_ext(rel)
        clean = str(new_name or "").strip()
        if ext and clean.lower().endswith("." + ext):
            clean = clean[: -(len(ext) + 1)]
        folder = posixpath.dirname(rel)
        new_rel = (f"{folder}/" if folder else "") + clean + (f".{ext}" if ext else "")
        self.check_new_path(new_rel)
        if new_rel == rel:
            return ok({"path": rel, "unchanged": True})
        return ok(
            self.relocate([(rel, new_rel)], {rel: new_rel}, update_links=update_links)
        )

    @vault_op
    def move_note(
        self, note: str, to: str, update_links: bool = True
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(
            note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
        )
        dest = str(to or "").replace("\\", "/").strip()
        stem, ext = split_ext(rel)
        target_is_folder = (
            dest in ("", "/")
            or dest.endswith("/")
            or self.abs_path(normalize_rel(dest) or "_").is_dir()
            or not dest.lower().endswith(f".{ext}" if ext else ".md")
        )
        if target_is_folder:
            folder = "" if dest in ("", "/") else normalize_rel(dest.strip("/"))
            if folder is None:
                raise VaultError(err(f"{to!r} is not a folder inside the vault."))
            new_rel = (f"{folder}/" if folder else "") + posixpath.basename(rel)
        else:
            new_rel = normalize_rel(dest.lstrip("/"))
            if new_rel is None:
                raise VaultError(err(f"{to!r} is not a path inside the vault."))
        self.check_new_path(new_rel)
        if new_rel == rel:
            return ok({"path": rel, "unchanged": True})
        return ok(
            self.relocate([(rel, new_rel)], {rel: new_rel}, update_links=update_links)
        )

    @vault_op
    def delete_note(self, note: str, permanent: bool = False) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(
            note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
        )
        linked_from = self._backlink_sources(rel, index)
        if permanent:
            self.abs_path(rel).unlink()
            result: Dict[str, Any] = {"path": rel, "deleted": "permanently"}
        else:
            result = {"path": rel, "moved_to_trash": self.to_trash(rel)}
        if linked_from:
            result["now_unresolved_links_in"] = linked_from[:20]
        return ok(result)

    @vault_op
    def list_trash(self, limit: int = 50) -> Dict[str, Any]:
        trash = self.root / TRASH_DIR
        if not trash.is_dir():
            return ok({"items": [], "total": 0})
        log = self._trash_log()
        items = []
        for entry in sorted(trash.rglob("*")):
            if not entry.is_file() or entry.name.startswith("."):
                continue
            rel = entry.relative_to(self.root).as_posix()
            info = log.get(rel) or {}
            original = info.get("original") or rel[len(TRASH_DIR) + 1 :]
            st = entry.stat()
            items.append(
                {
                    "trash_path": rel,
                    "original_path": original,
                    "deleted": iso_time(info["deleted"]) if info.get("deleted") else "",
                    "size": st.st_size,
                    "_ts": info.get("deleted") or st.st_mtime,
                }
            )
        items.sort(key=lambda x: x["_ts"], reverse=True)
        for item in items:
            item.pop("_ts")
        limit = max(1, min(int(limit or 50), 500))
        return ok({"items": items[:limit], "total": len(items)})

    @vault_op
    def restore_note(self, trash_path: str, to: Optional[str] = None) -> Dict[str, Any]:
        rel = normalize_rel(
            str(trash_path or "").replace("\\", "/").strip().lstrip("/")
        )
        if rel and not rel.startswith(TRASH_DIR + "/"):
            rel = f"{TRASH_DIR}/{rel}"
        if not rel or not self.abs_path(rel).exists():
            raise VaultError(
                err(
                    f"{trash_path!r} is not in the trash. list_obsidian_trash shows what is."
                )
            )
        log = self._trash_log()
        original = (log.get(rel) or {}).get("original") or rel[len(TRASH_DIR) + 1 :]
        target = normalize_rel(to) if to else original
        if target is None:
            raise VaultError(err(f"{to!r} is not a path inside the vault."))
        if self.abs_path(target).exists():
            raise VaultError(
                err(
                    f"{target} already exists. Restore it under another path with 'to'.",
                    path=target,
                )
            )
        dst = self.abs_path(target)
        dst.parent.mkdir(parents=True, exist_ok=True)
        self.abs_path(rel).rename(dst)
        log.pop(rel, None)
        self._save_trash_log(log)
        self.remember_write(target)
        return ok({"restored": target})

    # ----- search -----

    def _note_facts(self, rel: str) -> Dict[str, Any]:
        text = self.read_text(rel)
        props, _ = note_properties(text)
        return {"text": text, "props": props}

    @vault_op
    def search_notes(
        self,
        query: str,
        folder: Optional[str] = None,
        limit: int = 20,
        match_case: bool = False,
    ) -> Dict[str, Any]:
        if not str(query or "").strip():
            raise VaultError(err("query is empty."))
        groups = parse_query(str(query), bool(match_case))
        limit = max(1, min(int(limit or 20), 200))
        results = []
        for entry in self._notes(folder):
            text = self.read_text(entry.rel)
            hay = text if match_case else text.lower()
            lines = text.split("\n")
            hay_lines = hay.split("\n")
            props: Optional[Dict[str, Any]] = None
            tags: Optional[List[str]] = None
            matched_any = False
            hit_lines: set = set()
            name_hit = False
            for group in groups:
                group_hits: set = set()
                group_ok = True
                for term in group:
                    found = False
                    term_lines: set = set()
                    value = term.value if match_case else term.value.lower()
                    if term.op == "path":
                        found = term.value.lower() in entry.rel.lower()
                    elif term.op == "file":
                        found = term.value.lower() in entry.name.lower()
                    elif term.op == "tag":
                        if tags is None:
                            props = (
                                props if props is not None else note_properties(text)[0]
                            )
                            tags = note_tags(text, props)
                        found = any(tag_matches(t, term.value) for t in tags)
                    elif term.op == "property":
                        props = props if props is not None else note_properties(text)[0]
                        key = next(
                            (
                                k
                                for k in props
                                if k.lower() == (term.prop or "").lower()
                            ),
                            None,
                        )
                        actual = props.get(key) if key else None
                        if term.prop_value is None:
                            found = actual not in (None, "", [])
                        else:
                            items = actual if isinstance(actual, list) else [actual]
                            found = any(
                                term.prop_value.lower() in str(x).lower()
                                for x in items
                                if x is not None
                            )
                    elif term.op in ("task", "task-todo", "task-done"):
                        for task in scan_tasks(text):
                            if term.op == "task-todo" and task.done:
                                continue
                            if term.op == "task-done" and not task.done:
                                continue
                            body = task.text if match_case else task.text.lower()
                            if (
                                term.regex.search(task.text)
                                if term.regex
                                else value in body
                            ):
                                term_lines.add(task.line)
                        found = bool(term_lines)
                    elif term.op in ("line", "section"):
                        words = [w if match_case else w.lower() for w in term.words]
                        for i, line in enumerate(hay_lines):
                            if all(w in line for w in words):
                                term_lines.add(i)
                        found = bool(term_lines)
                    else:
                        if term.regex:
                            term_lines = {
                                i
                                for i, line in enumerate(lines)
                                if term.regex.search(line)
                            }
                            in_name = bool(term.regex.search(entry.name))
                        else:
                            term_lines = {
                                i for i, line in enumerate(hay_lines) if value in line
                            }
                            in_name = value in entry.name.lower()
                        found = bool(term_lines) or in_name
                        if in_name and not term.neg:
                            name_hit = True
                    if term.neg:
                        if found:
                            group_ok = False
                            break
                    else:
                        if not found:
                            group_ok = False
                            break
                        group_hits |= term_lines
                if group_ok:
                    matched_any = True
                    hit_lines |= group_hits
            if not matched_any:
                continue
            ordered = sorted(hit_lines)
            results.append(
                {
                    "path": entry.rel,
                    "name": entry.stem,
                    "match_count": len(ordered),
                    "matches": [
                        {"line": i + 1, "text": lines[i].strip()[:300]}
                        for i in ordered[:5]
                    ],
                    "_score": len(ordered) + (5 if name_hit else 0),
                    "_mtime": entry.mtime,
                }
            )
        results.sort(key=lambda r: (r["_score"], r["_mtime"]), reverse=True)
        for r in results:
            r.pop("_score")
            r.pop("_mtime")
        return ok(
            {
                "query": query,
                "results": results[:limit],
                "total": len(results),
                **({"truncated": True} if len(results) > limit else {}),
            }
        )

    @vault_op
    def find_notes_by_properties(
        self,
        where: Dict[str, Any],
        folder: Optional[str] = None,
        fields: Optional[List[str]] = None,
        sort_by: Optional[str] = None,
        descending: bool = False,
        limit: int = 50,
    ) -> Dict[str, Any]:
        if not isinstance(where, dict) or not where:
            raise VaultError(err('where is an object like {"status": "active"}.'))
        rows = []
        for entry in self._notes(folder):
            props, _ = note_properties(self.read_text(entry.rel))
            lowered = {k.lower(): v for k, v in props.items()}
            matched = True
            for key, condition in where.items():
                actual = lowered.get(str(key).lower())
                if str(key).lower() in ("tags", "tag") and actual is not None:
                    actual = property_tags({"tags": actual})
                    if isinstance(condition, str):
                        condition = normalize_tag(condition)
                if not property_matches(actual, condition):
                    matched = False
                    break
            if not matched:
                continue
            shown = (
                {f: lowered.get(str(f).lower()) for f in fields} if fields else props
            )
            rows.append(
                {
                    **note_summary(entry),
                    "properties": shown,
                    "_props": lowered,
                    "_e": entry,
                }
            )
        if sort_by:
            key = str(sort_by).lower()

            def sort_key(row: Dict[str, Any]) -> Tuple[int, Any]:
                if key in ("modified", "created", "name"):
                    e = row["_e"]
                    return (
                        0,
                        {
                            "modified": e.mtime,
                            "created": e.ctime,
                            "name": e.name.lower(),
                        }[key],
                    )
                value = row["_props"].get(key)
                if value is None:
                    return (1, "")
                num = _as_number(value)
                return (0, num if num is not None else str(value).lower())

            present = [r for r in rows if sort_key(r)[0] == 0]
            missing = [r for r in rows if sort_key(r)[0] == 1]
            try:
                present.sort(key=lambda r: sort_key(r)[1], reverse=bool(descending))
            except TypeError:
                present.sort(
                    key=lambda r: str(sort_key(r)[1]), reverse=bool(descending)
                )
            rows = present + missing
        limit = max(1, min(int(limit or 50), 500))
        for r in rows:
            r.pop("_props")
            r.pop("_e")
        return ok({"notes": rows[:limit], "total": len(rows)})

    @vault_op
    def list_recent_notes(
        self, limit: int = 20, since: Optional[str] = None, folder: Optional[str] = None
    ) -> Dict[str, Any]:
        cutoff = parse_when(since)
        entries = self._notes(folder)
        if cutoff:
            ts = cutoff.timestamp()
            entries = [e for e in entries if e.mtime >= ts]
        entries.sort(key=lambda e: e.mtime, reverse=True)
        limit = max(1, min(int(limit or 20), 200))
        return ok(
            {"notes": [note_summary(e) for e in entries[:limit]], "total": len(entries)}
        )

    @vault_op
    def get_open_notes(self) -> Dict[str, Any]:
        settings = self.settings
        data = settings.json("workspace.json")
        if not isinstance(data, dict):
            return ok(
                {
                    "active_note": None,
                    "open_tabs": [],
                    "recent_files": [],
                    "note": "Obsidian has not saved a layout for this vault yet.",
                }
            )
        leaves: List[Tuple[str, str]] = []

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if node.get("type") == "leaf":
                    state = (node.get("state") or {}).get("state") or {}
                    file = state.get("file")
                    if file:
                        leaves.append((str(node.get("id") or ""), str(file)))
                for child in node.get("children") or []:
                    walk(child)

        walk(data.get("main"))
        active_id = data.get("active")
        active = next((f for i, f in leaves if i == active_id), None)
        recent = [str(f) for f in data.get("lastOpenFiles") or [] if isinstance(f, str)]
        try:
            saved = (self.root / settings.config_dir / "workspace.json").stat().st_mtime
        except OSError:
            saved = 0
        return ok(
            {
                "active_note": active or (recent[0] if recent else None),
                "open_tabs": [f for _, f in leaves],
                "recent_files": recent[:15],
                "layout_saved": iso_time(saved) if saved else "",
            }
        )

    # ----- links -----

    def _backlink_sources(self, rel: str, index: Any) -> List[str]:
        sources = []
        for entry in index.notes:
            if entry.rel == rel:
                continue
            links, _ = scan_links(self.read_text(entry.rel))
            if any(
                link.linkpath and index.resolve(link.linkpath, entry.rel) == rel
                for link in links
            ):
                sources.append(entry.rel)
        return sources

    @vault_op
    def get_backlinks(
        self, note: str, include_unlinked: bool = False, limit: int = 100
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(
            note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
        )
        out = []
        total = 0
        for entry in index.entries:
            if entry.rel == rel or entry.ext not in (NOTE_EXT, "canvas"):
                continue
            text = self.read_text(entry.rel)
            if entry.ext == "canvas":
                if re.search(r'"file"\s*:\s*"' + re.escape(rel) + '"', text):
                    out.append(
                        {
                            "path": entry.rel,
                            "count": 1,
                            "mentions": [{"line": None, "text": "canvas card"}],
                        }
                    )
                    total += 1
                continue
            links, _ = scan_links(text)
            lines = text.split("\n")
            hits = [
                link
                for link in links
                if link.linkpath and index.resolve(link.linkpath, entry.rel) == rel
            ]
            if hits:
                total += len(hits)
                out.append(
                    {
                        "path": entry.rel,
                        "count": len(hits),
                        "mentions": [
                            {
                                "line": h.line + 1,
                                "text": lines[h.line].strip()[:300],
                                **({"embed": True} if h.embed else {}),
                            }
                            for h in hits[:5]
                        ],
                    }
                )
        out.sort(key=lambda x: x["count"], reverse=True)
        limit = max(1, min(int(limit or 100), 500))
        result: Dict[str, Any] = {
            "note": rel,
            "backlinks": out[:limit],
            "linking_notes": len(out),
            "links": total,
        }
        if include_unlinked and split_ext(rel)[1] == NOTE_EXT:
            result["unlinked_mentions"] = self._unlinked(rel, index, limit)
        return ok(result)

    def _unlinked(self, rel: str, index: Any, limit: int) -> List[Dict[str, Any]]:
        props, _ = note_properties(self.read_text(rel))
        names = [split_ext(rel)[0]]
        for key in ("aliases", "alias"):
            value = next((v for k, v in props.items() if k.lower() == key), None)
            if isinstance(value, list):
                names += [str(v) for v in value if v]
            elif value:
                names.append(str(value))
        patterns = [
            re.compile(r"(?<![\w\[])" + re.escape(n) + r"(?![\w\]])", re.I)
            for n in names
            if len(n) > 1
        ]
        out = []
        for entry in index.notes:
            if entry.rel == rel:
                continue
            text = self.read_text(entry.rel)
            masked = mask_frontmatter(mask_code(text))
            linked_lines = {
                link.line
                for link in scan_links(text)[0]
                if link.linkpath and index.resolve(link.linkpath, entry.rel) == rel
            }
            original = text.split("\n")
            for i, line in enumerate(masked.split("\n")):
                if i in linked_lines:
                    continue
                if any(p.search(line) for p in patterns):
                    out.append(
                        {
                            "path": entry.rel,
                            "line": i + 1,
                            "text": original[i].strip()[:300],
                        }
                    )
                    if len(out) >= limit:
                        return out
        return out

    @vault_op
    def get_outgoing_links(self, note: str) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(note, index=index)
        links, external = scan_links(self.read_text(rel))
        grouped: Dict[str, Dict[str, Any]] = {}
        for link in links:
            if not link.linkpath:
                continue
            target = index.resolve(link.linkpath, rel)
            key = (target or link.linkpath).lower()
            item = grouped.setdefault(
                key,
                {
                    "link": link.linkpath,
                    "path": target,
                    "count": 0,
                    "lines": [],
                    "embed": False,
                },
            )
            item["count"] += 1
            item["embed"] = item["embed"] or link.embed
            if len(item["lines"]) < 5:
                item["lines"].append(link.line + 1)
        items = list(grouped.values())
        return ok(
            {
                "note": rel,
                "links": [i for i in items if i["path"]],
                "unresolved": [i for i in items if not i["path"]],
                "external": [
                    {"url": e.url, "text": e.text, "line": e.line + 1} for e in external
                ][:200],
            }
        )

    @vault_op
    def list_unresolved_links(
        self, folder: Optional[str] = None, limit: int = 100
    ) -> Dict[str, Any]:
        index = self.index()
        grouped: Dict[str, Dict[str, Any]] = {}
        for entry in self._notes(folder, index):
            links, _ = scan_links(self.read_text(entry.rel))
            for link in links:
                if not link.linkpath or index.resolve(link.linkpath, entry.rel):
                    continue
                item = grouped.setdefault(
                    link.linkpath.lower(),
                    {"link": link.linkpath, "count": 0, "sources": []},
                )
                item["count"] += 1
                if len(item["sources"]) < 5:
                    item["sources"].append({"path": entry.rel, "line": link.line + 1})
        items = sorted(grouped.values(), key=lambda x: x["count"], reverse=True)
        limit = max(1, min(int(limit or 100), 1000))
        return ok({"unresolved": items[:limit], "total": len(items)})

    @vault_op
    def list_orphan_notes(
        self,
        folder: Optional[str] = None,
        limit: int = 100,
        include_attachments: bool = False,
    ) -> Dict[str, Any]:
        index = self.index()
        linked: set = set()
        for entry in index.entries:
            if entry.ext == NOTE_EXT:
                for link in scan_links(self.read_text(entry.rel))[0]:
                    if link.linkpath:
                        target = index.resolve(link.linkpath, entry.rel)
                        if target and target != entry.rel:
                            linked.add(target.lower())
            elif entry.ext == "canvas":
                for m in re.finditer(
                    r'"file"\s*:\s*"((?:[^"\\]|\\.)*)"', self.read_text(entry.rel)
                ):
                    linked.add(m.group(1).lower())
        base = clean_folder(folder)
        orphans = [
            e
            for e in index.entries
            if _in_folder(e.rel, base)
            and (e.is_note or (include_attachments and e.ext not in ("canvas", "base")))
            and e.rel.lower() not in linked
        ]
        orphans.sort(key=lambda e: e.mtime, reverse=True)
        limit = max(1, min(int(limit or 100), 1000))
        return ok(
            {
                "orphans": [note_summary(e) for e in orphans[:limit]],
                "total": len(orphans),
            }
        )

    # ----- properties -----

    @vault_op
    def set_properties(self, note: str, properties: Dict[str, Any]) -> Dict[str, Any]:
        rel = self.resolve(note)
        if not isinstance(properties, dict) or not properties:
            raise VaultError(err('properties is an object like {"status": "done"}.'))
        text = self.read_text(rel)
        _, problem = note_properties(text)
        if problem:
            raise VaultError(
                err(f"{rel}: {problem} Fix it in the note first (edit_obsidian_note).")
            )
        text = edit_properties(text, updates=self._typed(properties))
        self.write_text(rel, text)
        return ok({"path": rel, "properties": note_properties(text)[0]})

    @vault_op
    def remove_properties(self, note: str, names: List[str]) -> Dict[str, Any]:
        rel = self.resolve(note)
        names = [names] if isinstance(names, str) else list(names or [])
        if not names:
            raise VaultError(err("names lists the properties to remove."))
        text = self.read_text(rel)
        props, problem = note_properties(text)
        if problem:
            raise VaultError(err(f"{rel}: {problem}"))
        lowered = {k.lower() for k in props}
        missing = [n for n in names if str(n).lower() not in lowered]
        text = edit_properties(text, remove=[str(n) for n in names])
        self.write_text(rel, text)
        result = {"path": rel, "properties": note_properties(text)[0]}
        if missing:
            result["not_present"] = missing
        return ok(result)

    @vault_op
    def list_properties(self, folder: Optional[str] = None) -> Dict[str, Any]:
        types = {k.lower(): v for k, v in self.settings.property_types.items()}
        stats: Dict[str, Dict[str, Any]] = {}
        for entry in self._notes(folder):
            props, _ = note_properties(self.read_text(entry.rel))
            for key, value in props.items():
                item = stats.setdefault(
                    key.lower(),
                    {
                        "name": key,
                        "notes": 0,
                        "type": types.get(key.lower()),
                        "examples": [],
                    },
                )
                item["notes"] += 1
                if item["type"] is None:
                    item["inferred_type"] = infer_type(value)
                values = value if isinstance(value, list) else [value]
                for v in values:
                    if v in (None, "") or len(item["examples"]) >= 5:
                        continue
                    text = str(v)[:80]
                    if text not in item["examples"]:
                        item["examples"].append(text)
        items = sorted(stats.values(), key=lambda x: x["notes"], reverse=True)
        for item in items:
            if item["type"] is None:
                item["type"] = item.pop("inferred_type", "text")
            else:
                item.pop("inferred_type", None)
        return ok({"properties": items, "total": len(items)})

    @vault_op
    def rename_property(
        self, old_name: str, new_name: str, folder: Optional[str] = None
    ) -> Dict[str, Any]:
        old, new = str(old_name or "").strip(), str(new_name or "").strip()
        if not old or not new:
            raise VaultError(err("Give old_name and new_name."))
        changed, conflicts = [], []
        for entry in self._notes(folder):
            text = self.read_text(entry.rel)
            props, problem = note_properties(text)
            if problem:
                continue
            keys = {k.lower(): k for k in props}
            if old.lower() not in keys:
                continue
            if new.lower() in keys and new.lower() != old.lower():
                conflicts.append(entry.rel)
                continue
            self.write_text(
                entry.rel, edit_properties(text, rename={keys[old.lower()]: new})
            )
            changed.append(entry.rel)
        result = {"renamed_in": len(changed), "notes": changed[:100]}
        if conflicts:
            result["skipped_already_has_new_name"] = conflicts[:100]
        return ok(result)

    # ----- tags -----

    @vault_op
    def list_tags(
        self,
        folder: Optional[str] = None,
        prefix: Optional[str] = None,
        sort: str = "count",
        limit: int = 200,
    ) -> Dict[str, Any]:
        counts: Dict[str, Dict[str, Any]] = {}
        for entry in self._notes(folder):
            for tag in note_tags(self.read_text(entry.rel)):
                if prefix and not tag_matches(tag, prefix):
                    continue
                item = counts.setdefault(tag.lower(), {"tag": f"#{tag}", "notes": 0})
                item["notes"] += 1
        items = list(counts.values())
        if sort == "name":
            items.sort(key=lambda x: x["tag"].lower())
        else:
            items.sort(key=lambda x: (-x["notes"], x["tag"].lower()))
        limit = max(1, min(int(limit or 200), 2000))
        return ok({"tags": items[:limit], "total": len(items)})

    @vault_op
    def add_tags(self, note: str, tags: List[str]) -> Dict[str, Any]:
        rel = self.resolve(note)
        wanted = [
            _check_tag(t) for t in ([tags] if isinstance(tags, str) else tags or [])
        ]
        if not wanted:
            raise VaultError(err("tags lists the tags to add."))
        text = self.read_text(rel)
        props, problem = note_properties(text)
        if problem:
            raise VaultError(err(f"{rel}: {problem}"))
        current = property_tags(props)
        merged = current + [
            t for t in wanted if t.lower() not in {c.lower() for c in current}
        ]
        if merged == current:
            return ok({"path": rel, "tags": note_tags(text), "unchanged": True})
        text = edit_properties(text, updates={"tags": merged})
        self.write_text(rel, text)
        return ok({"path": rel, "tags": note_tags(text)})

    @vault_op
    def remove_tags(self, note: str, tags: List[str]) -> Dict[str, Any]:
        rel = self.resolve(note)
        wanted = {
            normalize_tag(t).lower()
            for t in ([tags] if isinstance(tags, str) else tags or [])
        }
        wanted.discard("")
        if not wanted:
            raise VaultError(err("tags lists the tags to remove."))
        text = self.read_text(rel)
        props, problem = note_properties(text)
        if problem:
            raise VaultError(err(f"{rel}: {problem}"))
        current = property_tags(props)
        kept = [t for t in current if t.lower() not in wanted]
        removed = len(current) - len(kept)
        if removed:
            text = (
                edit_properties(text, updates={"tags": kept})
                if kept
                else edit_properties(text, remove=["tags", "tag"])
            )
        hits = [h for h in scan_inline_tags(text) if h.tag.lower() in wanted]
        for hit in sorted(hits, key=lambda h: h.start, reverse=True):
            start, end = hit.start, hit.end
            if start > 0 and text[start - 1] in " \t":
                start -= 1
            elif end < len(text) and text[end] in " \t":
                end += 1
            text = text[:start] + text[end:]
        removed += len(hits)
        if not removed:
            return ok({"path": rel, "removed": 0, "tags": note_tags(text)})
        self.write_text(rel, text)
        return ok({"path": rel, "removed": removed, "tags": note_tags(text)})

    @vault_op
    def rename_tag(
        self, old_tag: str, new_tag: str, folder: Optional[str] = None
    ) -> Dict[str, Any]:
        old = normalize_tag(old_tag)
        new = _check_tag(new_tag)
        if not old:
            raise VaultError(err("old_tag is empty."))

        def mapped(tag: str) -> str:
            return new + tag[len(old) :]

        changed, occurrences = [], 0
        for entry in self._notes(folder):
            text = self.read_text(entry.rel)
            props, problem = note_properties(text)
            original = text
            count = 0
            current = property_tags(props) if not problem else []
            if any(tag_matches(t, old) for t in current):
                renamed = [mapped(t) if tag_matches(t, old) else t for t in current]
                count += sum(1 for t in current if tag_matches(t, old))
                text = edit_properties(text, updates={"tags": renamed})
            hits = [h for h in scan_inline_tags(text) if tag_matches(h.tag, old)]
            for hit in sorted(hits, key=lambda h: h.start, reverse=True):
                text = text[: hit.start] + "#" + mapped(hit.tag) + text[hit.end :]
            count += len(hits)
            if text != original:
                self.write_text(entry.rel, text)
                changed.append(entry.rel)
                occurrences += count
        return ok(
            {
                "notes_updated": len(changed),
                "occurrences": occurrences,
                "notes": changed[:100],
            }
        )
