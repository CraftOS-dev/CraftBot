"""Tasks, daily and periodic notes, and templates.

Tasks follow the Tasks plugin's conventions when it is on (its global
filter, done dates, recurrence placement) and its emoji format otherwise;
Dataview's ``[due:: date]`` fields are read and kept in that style.
Recurring tasks ("every 2 weeks", "every month when done") get their next
occurrence when completed, as the Tasks plugin would create it; other
rules are reported back so the user can complete them in Obsidian.
"""

from __future__ import annotations

import calendar
import posixpath
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ._core import VaultError, err, ok, vault_op
from ._notes import _clip, _in_folder, parse_when
from .markdown import (
    PRIORITY_EMOJI,
    STATUS_NAMES,
    edit_properties,
    parse_properties,
    parse_task,
    parse_task_text,
    scan_headings,
    scan_inline_tags,
    scan_tasks,
    set_task_description,
    set_task_field,
    set_task_priority,
    split_frontmatter,
    note_properties,
)
from .moment import DAYS, format_moment, start_of_week
from .vault import NOTE_EXT, clean_folder, normalize_rel, split_ext

TASKS_PLUGIN = "obsidian-tasks-plugin"
PERIODS = ("daily", "weekly", "monthly", "quarterly", "yearly")
_TEMPLATE_VAR = re.compile(r"\{\{\s*([A-Za-z]+)\s*(?::([^}]*?))?\s*\}\}")
_RECURRENCE = re.compile(
    r"^every\s+(?:(\d+)\s+)?(day|week|month|year)s?(\s+when\s+done)?$", re.I
)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _shift(d: date, unit: str, n: int) -> date:
    if unit == "day":
        return d + timedelta(days=n)
    if unit == "week":
        return d + timedelta(weeks=n)
    if unit == "month":
        return add_months(d, n)
    return add_months(d, 12 * n)


def period_start(period: str, when: date) -> date:
    if period == "weekly":
        return start_of_week(when)
    if period == "monthly":
        return when.replace(day=1)
    if period == "quarterly":
        return date(when.year, 3 * ((when.month - 1) // 3) + 1, 1)
    if period == "yearly":
        return date(when.year, 1, 1)
    return when


def apply_template(
    text: str,
    title: str,
    when: Optional[datetime] = None,
    date_format: str = "YYYY-MM-DD",
    time_format: str = "HH:mm",
) -> str:
    """Obsidian's template variables: {{title}}, {{date}}, {{time}},
    {{date:FORMAT}}, {{time:FORMAT}}, plus the Periodic Notes extras
    {{yesterday}}, {{tomorrow}} and {{monday:FORMAT}} ... {{sunday:FORMAT}}."""
    now = datetime.now()
    base = when or now
    weekdays = [d.lower() for d in DAYS]

    def render(m: re.Match) -> str:
        name, fmt = m.group(1).lower(), (m.group(2) or "").strip()
        if name == "title":
            return title
        if name == "date":
            return format_moment(base, fmt or date_format)
        if name == "time":
            return format_moment(now, fmt or time_format)
        if name == "yesterday":
            return format_moment(base - timedelta(days=1), fmt or date_format)
        if name == "tomorrow":
            return format_moment(base + timedelta(days=1), fmt or date_format)
        if name in weekdays:
            week = start_of_week(base.date())
            return format_moment(
                week + timedelta(days=weekdays.index(name)), fmt or date_format
            )
        return m.group(0)

    return _TEMPLATE_VAR.sub(render, text)


class PlanningMixin:
    # ----- templates -----

    def _templates_folder(self) -> str:
        return self.settings.templates["folder"]

    def _find_template(self, template: str, index: Any) -> str:
        folder = self._templates_folder()
        name = str(template or "").strip()
        if folder:
            for candidate in (f"{folder}/{name}", f"{folder}/{name}.{NOTE_EXT}"):
                hit = index.get(normalize_rel(candidate) or "")
                if hit and hit.is_note:
                    return hit.rel
        return self.resolve(name, index=index, what="template")

    def _template_text(
        self,
        template: str,
        title: str,
        *,
        index: Any = None,
        when: Optional[datetime] = None,
        date_format: Optional[str] = None,
    ) -> Tuple[str, List[str]]:
        index = index or self.index()
        rel = self._find_template(template, index)
        raw = self.read_text(rel)
        fmt = self.settings.templates
        text = apply_template(
            raw, title, when, date_format or fmt["date_format"], fmt["time_format"]
        )
        return text, self._templater_warning(raw)

    @vault_op
    def list_templates(self) -> Dict[str, Any]:
        folder = self._templates_folder()
        if not folder:
            return ok(
                {
                    "templates": [],
                    "note": (
                        "No template folder is set. In Obsidian: Settings > Core "
                        "plugins > Templates > Template folder location."
                    ),
                }
            )
        entries = [e for e in self.index().notes if _in_folder(e.rel, folder)]
        return ok(
            {
                "folder": folder,
                "templates": [
                    {"name": e.stem, "path": e.rel}
                    for e in sorted(entries, key=lambda e: e.rel.lower())
                ],
            }
        )

    @vault_op
    def insert_template(
        self, note: str, template: str, heading: Optional[str] = None
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(note, index=index)
        text, warnings = self._template_text(template, split_ext(rel)[0], index=index)
        tpl_fm, tpl_body, _ = split_frontmatter(text)
        current = self.read_text(rel)
        new, line, created = self.insert(current, tpl_body, heading=heading)
        if tpl_fm:
            tpl_props, _ = parse_properties(tpl_fm)
            existing = {k.lower() for k in note_properties(new)[0]}
            missing = {k: v for k, v in tpl_props.items() if k.lower() not in existing}
            if missing:
                new = edit_properties(new, updates=missing)
        self.write_text(rel, new)
        result: Dict[str, Any] = {"path": rel, "inserted_at_line": line + 1}
        if warnings:
            result["warnings"] = warnings
        return ok(result)

    # ----- tasks -----

    def _tasks_settings(self) -> Dict[str, Any]:
        settings = self.settings
        enabled = TASKS_PLUGIN in settings.community_plugins
        data = settings.plugin_data(TASKS_PLUGIN) if enabled else {}
        return {
            "enabled": enabled,
            "dataview_only": not enabled and "dataview" in settings.community_plugins,
            "global_filter": str(data.get("globalFilter") or "").strip(),
            "set_done_date": bool(data.get("setDoneDate", True)) if enabled else False,
            "set_cancelled_date": bool(data.get("setCancelledDate", True))
            if enabled
            else False,
            "set_created_date": bool(data.get("setCreatedDate", False))
            if enabled
            else False,
            "next_line": bool(data.get("recurrenceOnNextLine", False)),
        }

    @staticmethod
    def _task_view(rel: str, task: Any, heading: Optional[str]) -> Dict[str, Any]:
        fields = parse_task_text(task.text)
        view = {
            "ref": f"{rel}:{task.line + 1}",
            "path": rel,
            "line": task.line + 1,
            "status": task.status,
            "state": STATUS_NAMES.get(task.status, "custom"),
            "description": fields.pop("description"),
            "text": task.text,
        }
        if "done" in fields:
            fields["done_date"] = fields.pop("done")
        view.update(fields)
        tags = [f"#{h.tag}" for h in scan_inline_tags(task.text)]
        if tags:
            view["tags"] = tags
        if heading:
            view["heading"] = heading
        return view

    @vault_op
    def list_tasks(
        self,
        status: str = "open",
        folder: Optional[str] = None,
        note: Optional[str] = None,
        tag: Optional[str] = None,
        text: Optional[str] = None,
        due_from: Optional[str] = None,
        due_to: Optional[str] = None,
        overdue: bool = False,
        limit: int = 100,
    ) -> Dict[str, Any]:
        index = self.index()
        if note:
            entries = [index.get(self.resolve(note, index=index))]
        else:
            base = clean_folder(folder)
            entries = [e for e in index.notes if _in_folder(e.rel, base)]
        cfg = self._tasks_settings()
        lo = parse_when(due_from).date().isoformat() if due_from else None
        hi = parse_when(due_to).date().isoformat() if due_to else None
        today = date.today().isoformat()
        wanted_tag = str(tag or "").strip().lstrip("#").lower()
        status = str(status or "open")
        out = []
        for entry in entries:
            content = self.read_text(entry.rel)
            tasks = scan_tasks(content)
            if not tasks:
                continue
            headings = scan_headings(content)
            for task in tasks:
                if cfg["global_filter"] and cfg["global_filter"] not in task.text:
                    continue
                if status == "open" and (task.done or task.status == "-"):
                    continue
                if status == "done" and not task.done:
                    continue
                if status == "cancelled" and task.status != "-":
                    continue
                if len(status) == 1 and task.status != status:
                    continue
                heading = None
                for h in headings:
                    if h.line < task.line:
                        heading = h.text
                view = self._task_view(entry.rel, task, heading)
                due = view.get("due")
                if lo and (not due or due < lo):
                    continue
                if hi and (not due or due > hi):
                    continue
                if overdue and (not due or due >= today or task.done):
                    continue
                if wanted_tag and not any(
                    t[1:].lower() == wanted_tag
                    or t[1:].lower().startswith(wanted_tag + "/")
                    for t in view.get("tags", [])
                ):
                    continue
                if text and str(text).lower() not in task.text.lower():
                    continue
                out.append(view)
        out.sort(key=lambda v: (v.get("due") or "9999", v["path"].lower(), v["line"]))
        limit = max(1, min(int(limit or 100), 1000))
        return ok({"tasks": out[:limit], "total": len(out)})

    def _locate_task(
        self, ref: str, match: Optional[str]
    ) -> Tuple[str, List[str], Any]:
        raw = str(ref or "").strip()
        path_part, sep, line_part = raw.rpartition(":")
        if not sep or not line_part.strip().isdigit():
            path_part, line_part = raw, ""
        rel = self.resolve(path_part)
        lines = self.read_text(rel).split("\n")
        task = None
        if line_part:
            idx = int(line_part) - 1
            if 0 <= idx < len(lines):
                task = parse_task(lines[idx], idx)
        hint = str(match or "").strip().lower()
        if hint and (task is None or hint not in task.text.lower()):
            candidates = [
                t for t in scan_tasks("\n".join(lines)) if hint in t.text.lower()
            ]
            if len(candidates) == 1:
                task = candidates[0]
            elif len(candidates) > 1:
                raise VaultError(
                    err(
                        f"{len(candidates)} tasks in {rel} contain {match!r}. Use the ref.",
                        refs=[f"{rel}:{t.line + 1}" for t in candidates[:20]],
                    )
                )
            else:
                raise VaultError(err(f"No task containing {match!r} in {rel}."))
        if task is None:
            where = f"Line {line_part} of {rel}" if line_part else rel
            raise VaultError(
                err(
                    f"{where} is not a task. List tasks again (list_obsidian_tasks) to "
                    "get current refs, or pass match with part of the task text."
                )
            )
        return rel, lines, task

    def _new_task_line(
        self,
        text: str,
        due: Optional[str],
        scheduled: Optional[str],
        start: Optional[str],
        priority: Optional[str],
        tags: Optional[List[str]],
        recurrence: Optional[str],
    ) -> str:
        cfg = self._tasks_settings()
        body = str(text or "").strip()
        if not body:
            raise VaultError(err("The task text is empty."))
        for tag in [tags] if isinstance(tags, str) else tags or []:
            clean = str(tag).strip().lstrip("#")
            if clean and f"#{clean}".lower() not in body.lower():
                body += f" #{clean}"
        if cfg["global_filter"] and cfg["global_filter"] not in body:
            body = f"{cfg['global_filter']} {body}"
        if priority:
            if str(priority).lower() not in PRIORITY_EMOJI:
                raise VaultError(
                    err("priority is one of highest, high, medium, low, lowest.")
                )
            body = set_task_priority(body, priority)
        if recurrence:
            rule = str(recurrence).strip()
            if not rule.lower().startswith("every"):
                rule = f"every {rule}"
            body += f" 🔁 {rule}"
        dataview = cfg["dataview_only"]
        if cfg["set_created_date"]:
            body = set_task_field(body, "created", date.today().isoformat(), dataview)
        for field_name, value in (
            ("start", start),
            ("scheduled", scheduled),
            ("due", due),
        ):
            if value:
                body = set_task_field(
                    body, field_name, parse_when(value).date().isoformat(), dataview
                )
        return f"- [ ] {body}"

    @vault_op
    def add_task(
        self,
        text: str,
        note: Optional[str] = None,
        heading: Optional[str] = None,
        due: Optional[str] = None,
        scheduled: Optional[str] = None,
        start: Optional[str] = None,
        priority: Optional[str] = None,
        tags: Optional[List[str]] = None,
        recurrence: Optional[str] = None,
    ) -> Dict[str, Any]:
        line = self._new_task_line(
            text, due, scheduled, start, priority, tags, recurrence
        )
        if note:
            rel = self.resolve(note)
        else:
            rel, _ = self._ensure_periodic("daily", date.today())
        new, idx, created = self.insert(self.read_text(rel), line, heading=heading)
        self.write_text(rel, new)
        result = {"ref": f"{rel}:{idx + 1}", "path": rel, "task": line}
        if created:
            result["heading_created"] = heading
        return ok(result)

    def _next_occurrence(self, task: Any) -> Tuple[Optional[str], Optional[str]]:
        fields = parse_task_text(task.text)
        rule = str(fields.get("recurrence") or "").strip()
        if not rule:
            return None, None
        m = _RECURRENCE.match(rule)
        if not m:
            return None, (
                f"This task repeats ({rule}); its next occurrence was not created "
                "because CraftBot only repeats 'every N days/weeks/months/years'. "
                "Complete it in Obsidian to let the Tasks plugin create it."
            )
        n, unit, when_done = int(m.group(1) or 1), m.group(2).lower(), bool(m.group(3))
        dates = {k: fields[k] for k in ("due", "scheduled", "start") if fields.get(k)}
        if not dates:
            return None, None
        ref_key = next(k for k in ("due", "scheduled", "start") if k in dates)
        ref_date = date.fromisoformat(dates[ref_key])
        new_ref = _shift(date.today() if when_done else ref_date, unit, n)
        text = task.text
        for key, value in dates.items():
            old = date.fromisoformat(value)
            new = new_ref + (old - ref_date)
            text = set_task_field(text, key, new.isoformat())
        for key in ("done", "cancelled"):
            text = set_task_field(text, key, None)
        return f"{task.prefix}{task.marker} [ ] {text}", None

    @vault_op
    def complete_task(
        self, ref: str, done: bool = True, match: Optional[str] = None
    ) -> Dict[str, Any]:
        rel, lines, task = self._locate_task(ref, match)
        cfg = self._tasks_settings()
        warning = None
        inserted = None
        if done:
            if task.done:
                return ok({"ref": f"{rel}:{task.line + 1}", "already": "done"})
            task.status = "x"
            if cfg["set_done_date"]:
                task.text = set_task_field(task.text, "done", date.today().isoformat())
            inserted, warning = self._next_occurrence(task)
        else:
            if not task.done:
                return ok({"ref": f"{rel}:{task.line + 1}", "already": "open"})
            task.status = " "
            task.text = set_task_field(task.text, "done", None)
        lines[task.line] = task.render()
        line_no = task.line
        if inserted:
            at = task.line + 1 if cfg["next_line"] else task.line
            lines.insert(at, inserted)
            if at == task.line:
                line_no += 1
        self.write_text(rel, "\n".join(lines))
        result: Dict[str, Any] = {"ref": f"{rel}:{line_no + 1}", "task": lines[line_no]}
        if inserted:
            result["next_occurrence"] = inserted.strip()
        if warning:
            result["warning"] = warning
        return ok(result)

    @vault_op
    def update_task(
        self,
        ref: str,
        match: Optional[str] = None,
        new_text: Optional[str] = None,
        due: Optional[str] = None,
        scheduled: Optional[str] = None,
        start: Optional[str] = None,
        priority: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        rel, lines, task = self._locate_task(ref, match)
        text = task.text
        if new_text is not None and str(new_text).strip():
            text = set_task_description(text, str(new_text))
        for field_name, value in (
            ("due", due),
            ("scheduled", scheduled),
            ("start", start),
        ):
            if value is None:
                continue
            clean = str(value).strip()
            text = set_task_field(
                text,
                field_name,
                parse_when(clean).date().isoformat()
                if clean and clean.lower() != "none"
                else None,
            )
        if priority is not None:
            clean = str(priority).strip().lower()
            if clean not in PRIORITY_EMOJI and clean not in ("", "none", "normal"):
                raise VaultError(
                    err(
                        "priority is one of highest, high, medium, low, lowest or none."
                    )
                )
            text = set_task_priority(text, clean if clean in PRIORITY_EMOJI else None)
        if status is not None:
            char = str(status)
            named = {v: k for k, v in STATUS_NAMES.items()}
            char = {"open": " ", "todo": " ", "done": "x"}.get(
                char.lower(), named.get(char.lower(), char)
            )
            if len(char) != 1:
                raise VaultError(
                    err(
                        "status is open, done, cancelled, in progress or one checkbox character."
                    )
                )
            task.status = char
        task.text = text
        lines[task.line] = task.render()
        self.write_text(rel, "\n".join(lines))
        return ok({"ref": f"{rel}:{task.line + 1}", "task": lines[task.line]})

    @vault_op
    def delete_task(self, ref: str, match: Optional[str] = None) -> Dict[str, Any]:
        rel, lines, task = self._locate_task(ref, match)
        removed = lines.pop(task.line)
        self.write_text(rel, "\n".join(lines))
        return ok({"path": rel, "deleted": removed.strip()})

    # ----- daily and periodic notes -----

    def _periodic_path(
        self, period: str, when: date
    ) -> Tuple[str, Dict[str, Any], date]:
        if period not in PERIODS:
            raise VaultError(err(f"period is one of {', '.join(PERIODS)}."))
        cfg = self.settings.periodic(period)
        start = period_start(period, when)
        name = format_moment(start, cfg["format"])
        rel = normalize_rel(
            posixpath.join(cfg["folder"], name) if cfg["folder"] else name
        )
        if not rel:
            raise VaultError(
                err(f"The {period} note format {cfg['format']!r} gives no file name.")
            )
        return f"{rel}.{NOTE_EXT}", cfg, start

    def _ensure_periodic(self, period: str, when: date) -> Tuple[str, bool]:
        rel, cfg, start = self._periodic_path(period, when)
        if self.abs_path(rel).is_file():
            return rel, False
        text = ""
        if cfg["template"]:
            index = self.index()
            try:
                text, _ = self._template_text(
                    cfg["template"],
                    split_ext(rel)[0],
                    index=index,
                    when=datetime.combine(start, datetime.now().time()),
                    date_format=cfg["format"],
                )
            except VaultError:
                text = ""
        self.write_text(rel, text, new=True)
        return rel, True

    def _periodic_view(
        self, rel: str, created: bool, when: date, period: str
    ) -> Dict[str, Any]:
        text = self.read_text(rel)
        props, _ = note_properties(text)
        _, body, _ = split_frontmatter(text)
        body, truncated = _clip(body, 40_000)
        view = {
            "path": rel,
            "period": period,
            "date": when.isoformat(),
            "created": created,
            "properties": props,
            "content": body,
        }
        if truncated:
            view["truncated"] = True
        return view

    @vault_op
    def get_daily_note(
        self, date: Optional[str] = None, create: bool = True
    ) -> Dict[str, Any]:
        when = (parse_when(date) or datetime.now()).date()
        if create:
            rel, created = self._ensure_periodic("daily", when)
        else:
            rel, _, _ = self._periodic_path("daily", when)
            if not self.abs_path(rel).is_file():
                return ok({"path": rel, "date": when.isoformat(), "exists": False})
            created = False
        return ok(self._periodic_view(rel, created, when, "daily"))

    @vault_op
    def append_to_daily_note(
        self, content: str, heading: Optional[str] = None, date: Optional[str] = None
    ) -> Dict[str, Any]:
        if not str(content or "").strip():
            raise VaultError(err("Nothing to add: content is empty."))
        when = (parse_when(date) or datetime.now()).date()
        rel, created = self._ensure_periodic("daily", when)
        text, line, heading_created = self.insert(
            self.read_text(rel), content, heading=heading
        )
        self.write_text(rel, text)
        result = {
            "path": rel,
            "date": when.isoformat(),
            "added_at_line": line + 1,
            "note_created": created,
        }
        if heading_created:
            result["heading_created"] = heading
        return ok(result)

    @vault_op
    def list_daily_notes(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        include_content: bool = False,
    ) -> Dict[str, Any]:
        end = (parse_when(end_date) or datetime.now()).date()
        start = (
            parse_when(start_date)
            or datetime.combine(end - timedelta(days=6), datetime.min.time())
        ).date()
        if start > end:
            start, end = end, start
        if (end - start).days > 366:
            raise VaultError(err("Ask for at most a year of daily notes at a time."))
        index = self.index()
        notes = []
        day = start
        while day <= end:
            rel, _, _ = self._periodic_path("daily", day)
            entry = index.get(rel)
            if entry:
                item: Dict[str, Any] = {
                    "date": day.isoformat(),
                    "path": entry.rel,
                    "size": entry.size,
                }
                if include_content:
                    _, body, _ = split_frontmatter(self.read_text(entry.rel))
                    item["content"], cut = _clip(body, 4000)
                    if cut:
                        item["truncated"] = True
                notes.append(item)
            day += timedelta(days=1)
        cfg = self.settings.periodic("daily")
        return ok(
            {
                "from": start.isoformat(),
                "to": end.isoformat(),
                "notes": notes,
                "folder": cfg["folder"],
                "format": cfg["format"],
            }
        )

    @vault_op
    def get_periodic_note(
        self, period: str, date: Optional[str] = None, create: bool = True
    ) -> Dict[str, Any]:
        period = str(period or "").strip().lower()
        when = (parse_when(date) or datetime.now()).date()
        if create:
            rel, created = self._ensure_periodic(period, when)
        else:
            rel, _, _ = self._periodic_path(period, when)
            if not self.abs_path(rel).is_file():
                return ok({"path": rel, "period": period, "exists": False})
            created = False
        return ok(self._periodic_view(rel, created, period_start(period, when), period))
