"""Wispr Flow client: meetings, notes, calendar, tasks, and speech to text.

Two separate services with two ways in. The sign-in opens the user's own data
through Wispr Flow's hosted server; an API key from the developer platform
opens the dictation API. Each action says which one it needs.
"""

from __future__ import annotations

import base64
import json as jsonlib
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._mcp import McpTools
from .._rest import (
    ApiError,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    save_file,
    text,
    within,
)
from ._audio import load

HOSTED = "https://api.wisprflow.ai/connect/mcp"
AUTH = "https://mcp-auth.wisprflow.com/oauth2"
DICTATION = "https://platform-api.wisprflow.ai/api/v1/dash/api"
SOUNDS = {
    ".wav",
    ".mp3",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".flac",
    ".webm",
    ".mp4",
    ".wma",
}

_UTC = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?(?:Z|\+00:00)")
# The note at the end of a long text that says where to read on.
_MORE = re.compile(r"[^\n]*(?:start_char|offset)\D{0,20}(\d+)[^\n]*$", re.I)
_STEPS = re.compile(r"next steps?|action items?|to-?dos?|follow[- ]?ups?", re.I)
_PARTS = 60


@dataclass
class WisprFlowCredential(RestCredential):
    pass


WISPR_FLOW = IntegrationSpec(
    name="wispr_flow",
    platform_id="wispr_flow",
    cred_class=WisprFlowCredential,
    cred_file="wispr_flow.json",
)
SIGN_IN = SignIn(
    authorize_url=f"{AUTH}/authorize",
    token_url=f"{AUTH}/token",
    scopes=("openid", "email", "profile", "offline_access"),
    register_url=f"{AUTH}/register",
    registration_file="wispr_flow_app.json",
    resource=HOSTED,
)


# ── values ──────────────────────────────────────────────────────────────


def utc(value: Any) -> Optional[datetime]:
    """A UTC time of the server, without its fraction of a second: Python 3.10
    reads only fractions of three or six digits."""
    found = _UTC.fullmatch(str(value))
    return datetime.fromisoformat(f"{found[1]}+00:00") if found else None


def local(value: Any) -> Any:
    """The answer with every UTC time in this computer's time zone."""
    if isinstance(value, dict):
        return {k: local(v) for k, v in value.items()}
    if isinstance(value, list):
        return [local(v) for v in value]
    found = utc(value) if isinstance(value, str) else None
    return found.astimezone().isoformat(timespec="minutes") if found else value


def moment(value: Any, end: bool = False) -> Optional[str]:
    """A day or time of the user with its time zone. ``end``: a day means its
    end."""
    given = str(value or "").strip()
    if not given:
        return None
    try:
        found = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", given))
    except ValueError:
        raise ValueError(
            f"'{given}' is not a date. Use 2027-01-15 or 2027-01-15T14:00."
        ) from None
    if end and len(given) <= 10:
        found += timedelta(days=1)
    return found.astimezone().isoformat(timespec="seconds")


def rows_of(answer: Any) -> List[Dict[str, Any]]:
    """The rows of a list answer, whatever their key is."""
    if isinstance(answer, list):
        return answer
    if isinstance(answer, dict):
        for value in answer.values():
            if isinstance(value, list) and all(isinstance(v, dict) for v in value):
                return value
    return []


def id_of(row: Dict[str, Any], *names: str) -> str:
    return next((text(row[n]) for n in (*names, "id") if row.get(n)), "")


def steps_in(summary: str) -> str:
    """The section of a summary that holds the next steps."""
    kept: List[str] = []
    inside = False
    for line in str(summary or "").splitlines():
        head = re.match(r"\s*(#{1,6}\s+|\*\*)(.+?)(\*\*)?:?\s*$", line)
        if head:
            inside = bool(_STEPS.search(head[2]))
            continue
        if inside:
            kept.append(line)
    return "\n".join(kept).strip()


def claims_of(token: str) -> Dict[str, Any]:
    """What a sign-in token says about the user. It was just received from
    Wispr Flow, so its signature is not checked again."""
    try:
        body = token.split(".")[1]
        return jsonlib.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError):
        return {}


@register_client
class WisprFlowClient(RestClient):
    spec = WISPR_FLOW
    PLATFORM_ID = WISPR_FLOW.platform_id
    SERVICE = "Wispr Flow"
    CREDENTIAL = WisprFlowCredential
    SIGN_IN = SIGN_IN

    def __init__(self) -> None:
        super().__init__()
        self._hosted = McpTools(self, HOSTED)

    # ── the hosted server ────────────────────────────────────────────

    def _tool(self, _name: str, _safe: bool = True, **given: Any) -> Any:
        """One tool of the user's own data."""
        if self._load().kind != "oauth":
            raise ValueError(
                "Meetings, notes, calendar and tasks need the Wispr Flow sign-in. "
                "This account is connected with an API key, which only turns audio "
                "into text. Connect Wispr Flow in Settings with Use OAuth Instead."
            )
        try:
            return self._hosted.call(_name, clean(given), safe=_safe)
        except ApiError as e:
            if _name in self._hosted.known():
                raise
            raise ApiError(
                f"Wispr Flow does not offer this for the account ({_name}). Notetaker "
                "and MCP access must be on in Wispr Flow's settings, and an "
                "organization can turn them off."
            ) from e

    def _whole(self, name: str, field: str, view: str, **given: Any) -> Dict[str, Any]:
        """An answer whose long ``field`` is read to its end, part by part."""
        answer = self._tool(name, **given)
        if not isinstance(answer, dict):
            return {field: answer}
        parts: List[str] = []
        part, seen = answer.get(field), -1
        for _n in range(_PARTS):
            more = _MORE.search(part.rstrip()) if isinstance(part, str) else None
            if not more or int(more[1]) <= seen:
                parts.append(part or "")
                break
            parts.append(part[: more.start()].removesuffix("\n"))
            seen = int(more[1])
            following = self._tool(name, **{**given, view: {"start_char": seen}})
            part = following.get(field) if isinstance(following, dict) else following
        if len(parts) > 1:
            answer = {**answer, field: "".join(parts)}
        return answer

    def list_tools(self) -> Result:
        """Everything the account may use, also of the services the user
        connected in Wispr Flow (Gmail, Slack, Notion...)."""
        self._tool("get_account_info")
        found = []
        for name, tool in sorted(self._hosted.known(fresh=True).items()):
            schema = tool.get("inputSchema") or {}
            needed = schema.get("required") or []
            fields = schema.get("properties") or {}
            found.append(
                compact(
                    {
                        "name": name,
                        "description": str(tool.get("description") or "")[:300],
                        "inputs": {
                            k: f"{v.get('type') or 'any'}"
                            f"{' (required)' if k in needed else ''}"
                            for k, v in fields.items()
                        },
                    }
                )
            )
        return ok({"tools": found})

    def call_tool(self, name: str, inputs: Optional[Dict[str, Any]] = None) -> Result:
        return ok(local(self._tool(name, False, **(inputs or {}))))

    def get_account(self) -> Result:
        cred = self._load()
        if cred.kind != "oauth":
            return ok({"connected_with": "API key", "can": "turn audio into text"})
        told = self._tool("get_account_info")
        out = told if isinstance(told, dict) else {"name": told}
        return ok(compact({"email": cred.email, **out, "connected_with": "sign-in"}))

    # ── meetings ─────────────────────────────────────────────────────

    def search_meetings(
        self,
        words: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        all_attendees: bool = False,
        limit: int = 25,
        page: Optional[str] = None,
    ) -> Result:
        answer = self._tool(
            "search_meetings",
            query=words,
            since=moment(since),
            until=moment(until, end=True),
            attendee_emails=attendees or None,
            attendee_match="all" if all_attendees and attendees else None,
            limit=within(limit, 200),
            cursor=page,
        )
        return ok(local(answer))

    def get_meeting(self, meeting_id: str) -> Result:
        """Summary, notes and people, without the transcript."""
        answer = self._whole(
            "get_meeting", "content", "view_content", meeting_id=meeting_id
        )
        return ok(local(answer))

    def _transcript(self, meeting_id: str) -> str:
        answer = self._whole(
            "get_meeting",
            "transcript",
            "view_transcript",
            meeting_id=meeting_id,
            view_transcript={},
        )
        found = answer.get("transcript")
        if isinstance(found, dict):
            found = found.get("text") or found.get("content")
        return text(found)

    def get_transcript(self, meeting_id: str) -> Result:
        found = self._transcript(meeting_id)
        if not found:
            raise ValueError("Wispr Flow has no transcript of this meeting.")
        return ok({"meeting_id": meeting_id, "transcript": found})

    def get_event_meeting(self, calendar_id: str) -> Result:
        answer = self._whole(
            "get_meeting_by_calendar_id",
            "content",
            "view_content",
            calendar_id=calendar_id,
        )
        return ok(local(answer))

    def list_meeting_series(
        self, meeting_id: str, limit: int = 25, page: Optional[str] = None
    ) -> Result:
        answer = self._tool(
            "list_meeting_series",
            meeting_id=meeting_id,
            limit=within(limit, 200),
            cursor=page,
        )
        return ok(local(answer))

    def get_meeting_people(self, meeting_id: str) -> Result:
        """Who was there. Contact details come along when they are offered."""
        answer = self._tool("get_meeting_participants_enriched", meeting_id=meeting_id)
        if not isinstance(answer, dict):
            return ok(answer)
        ids = [r["contact_id"] for r in rows_of(answer) if r.get("contact_id")]
        if ids and "get_participant_contacts" in self._hosted.known():
            answer = {
                **answer,
                "contacts": self._tool("get_participant_contacts", contact_ids=ids),
            }
        return ok(local(answer))

    def open_shared_link(self, url: str, transcript: bool = False) -> Result:
        if not transcript:
            return ok(local(self._tool("resolve_share_link", url=url)))
        answer = self._whole(
            "resolve_share_link",
            "transcript",
            "view_transcript",
            url=url,
            view_transcript={},
        )
        return ok(local(answer))

    def _meetings(
        self, since: Optional[str], until: Optional[str], attendees: Any, most: int
    ) -> Iterator[Dict[str, Any]]:
        """Meetings of a period, page after page."""
        page, count = None, 0
        while count < most:
            answer = self._tool(
                "search_meetings",
                since=moment(since),
                until=moment(until, end=True),
                attendee_emails=attendees or None,
                limit=min(most - count, 200),
                cursor=page,
            )
            rows = rows_of(answer)
            for row in rows:
                yield row
            count += len(rows)
            page = answer.get("next_cursor") if isinstance(answer, dict) else None
            if not rows or not page:
                return

    @staticmethod
    def _headline(row: Dict[str, Any]) -> Dict[str, Any]:
        start = next(
            (row[k] for k in ("start", "start_time", "started_at") if row.get(k)), None
        )
        return compact(
            {
                "meeting_id": id_of(row, "meeting_id"),
                "title": row.get("title"),
                "start": local(start),
                "share_link": row.get("share_link"),
            }
        )

    def find_in_transcripts(
        self,
        words: str,
        since: str,
        until: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        most_meetings: int = 20,
    ) -> Result:
        """Wispr Flow's search does not look into transcripts, so they are
        read here."""
        wanted = [w for w in str(words).lower().split() if w]
        if not wanted:
            raise ValueError("Say which words to look for.")
        most = within(most_meetings, 60)
        meetings = [
            m
            for m in self._meetings(since, until, attendees, most)
            if m.get("has_transcript") is not False
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            texts = list(
                pool.map(lambda m: self._transcript(id_of(m, "meeting_id")), meetings)
            )
        found = []
        for meeting, said in zip(meetings, texts):
            lines = [x for x in said.splitlines() if x.strip()]
            hits = [
                n
                for n, line in enumerate(lines)
                if all(w in line.lower() for w in wanted)
            ]
            if hits:
                quotes = ["\n".join(lines[max(0, n - 1) : n + 2]) for n in hits[:5]]
                found.append(
                    {**self._headline(meeting), "count": len(hits), "quotes": quotes}
                )
        return ok({"read": len(meetings), "found": found})

    def list_action_items(
        self,
        since: str,
        until: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        most_meetings: int = 20,
    ) -> Result:
        """The next steps from the summaries of a period."""
        rows = list(self._meetings(since, until, attendees, within(most_meetings, 60)))

        def read(row: Dict[str, Any]) -> str:
            answer = self._tool("get_meeting", meeting_id=id_of(row, "meeting_id"))
            return steps_in(answer.get("summary")) if isinstance(answer, dict) else ""

        with ThreadPoolExecutor(max_workers=4) as pool:
            steps = list(pool.map(read, rows))
        found = [
            {**self._headline(r), "next_steps": s} for r, s in zip(rows, steps) if s
        ]
        return ok({"meetings_read": len(rows), "meetings": found})

    def get_meeting_stats(
        self, since: str, until: Optional[str] = None, most_meetings: int = 500
    ) -> Result:
        """How many meetings, how long, and with whom."""
        count, seconds = 0, 0.0
        people: Dict[str, int] = {}
        days: Dict[str, int] = {}
        for row in self._meetings(since, until, None, within(most_meetings, 1000)):
            count += 1
            start, end = (
                next((row[k] for k in names if row.get(k)), None)
                for names in (("start", "start_time"), ("end", "end_time"))
            )
            begun, ended = utc(start), utc(end)
            if begun:
                day = begun.astimezone().strftime("%Y-%m-%d")
                days[day] = days.get(day, 0) + 1
                if ended:
                    seconds += max((ended - begun).total_seconds(), 0)
            for person in row.get("attendees") or []:
                name = person.get("name") if isinstance(person, dict) else person
                if name:
                    people[str(name)] = people.get(str(name), 0) + 1
        often = sorted(people.items(), key=lambda p: (-p[1], p[0]))[:20]
        return ok(
            {
                "meetings": count,
                "hours": round(seconds / 3600, 1),
                "per_day": dict(sorted(days.items())),
                "people": dict(often),
            }
        )

    def save_meeting(
        self, meeting_id: str, folder: str, transcript: bool = True
    ) -> Result:
        """The meeting as a Markdown file."""
        answer = local(
            self._whole("get_meeting", "content", "view_content", meeting_id=meeting_id)
        )
        title = text(answer.get("title")) or f"Meeting {meeting_id}"
        head = self._headline(answer)
        people = [
            text(p.get("name") if isinstance(p, dict) else p)
            for p in answer.get("attendees") or []
        ]
        parts = [f"# {title}", ""]
        parts += [f"- When: {head['start']}"] if head.get("start") else []
        parts += [f"- People: {', '.join(p for p in people if p)}"] if people else []
        parts += [f"- Link: {head['share_link']}"] if head.get("share_link") else []
        for name, field in (("Summary", "summary"), ("Notes", "content")):
            if text(answer.get(field)):
                parts += ["", f"## {name}", "", text(answer[field])]
        if transcript:
            said = self._transcript(meeting_id)
            parts += ["", "## Transcript", "", said] if said else []
        data = ("\n".join(parts) + "\n").encode("utf-8")
        return ok({"file": save_file(folder, f"{title}.md", data)})

    # ── notes ────────────────────────────────────────────────────────

    def search_notes(
        self, words: Optional[str] = None, limit: int = 25, page: Optional[str] = None
    ) -> Result:
        answer = self._tool(
            "search_scratchpad_notes",
            query=words,
            limit=within(limit, 200),
            cursor=page,
        )
        return ok(local(answer))

    def get_note(self, note_id: str) -> Result:
        answer = self._whole(
            "get_scratchpad_note", "content", "view_content", note_id=note_id
        )
        return ok(local(answer))

    def save_note(self, note_id: str, folder: str) -> Result:
        answer = self._whole(
            "get_scratchpad_note", "content", "view_content", note_id=note_id
        )
        words = text(answer.get("content") or answer.get("text"))
        if not words:
            raise ValueError("This note is empty.")
        title = text(answer.get("title")) or words.splitlines()[0].strip("# ")[:60]
        return ok({"file": save_file(folder, f"{title}.md", (words + "\n").encode())})

    # ── calendar ─────────────────────────────────────────────────────

    def list_upcoming(
        self, hours: int = 24, limit: int = 25, page: Optional[str] = None
    ) -> Result:
        answer = self._tool(
            "list_upcoming_meetings",
            window_hours=within(hours, 168),
            limit=within(limit, 50),
            cursor=page,
        )
        return ok(local(answer))

    def search_events(
        self,
        words: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        all_attendees: bool = False,
        limit: int = 25,
        page: Optional[str] = None,
    ) -> Result:
        answer = self._tool(
            "search_calendar_events",
            query=words,
            since=moment(since),
            until=moment(until, end=True),
            attendee_emails=attendees or None,
            attendee_match="all" if all_attendees and attendees else None,
            limit=within(limit, 200),
            cursor=page,
        )
        return ok(local(answer))

    def get_event(self, calendar_id: str) -> Result:
        return ok(local(self._tool("get_calendar_event", calendar_id=calendar_id)))

    def get_briefing(self, calendar_id: str) -> Result:
        return ok(local(self._tool("get_upcoming_meeting", calendar_id=calendar_id)))

    def prepare_meeting(
        self, calendar_id: Optional[str] = None, past_meetings: int = 3
    ) -> Result:
        """The next meeting (or a given one) with its briefing, and what was
        agreed the last times with the same people."""
        if calendar_id:
            event = self._tool("get_upcoming_meeting", calendar_id=calendar_id)
        else:
            coming = rows_of(
                self._tool("list_upcoming_meetings", window_hours=168, limit=1)
            )
            if not coming:
                raise ValueError("There is no meeting in the next 7 days.")
            event = coming[0]
        own = self._load().email.lower()
        people = [
            text(p.get("email"))
            for p in (event.get("attendees") or [] if isinstance(event, dict) else [])
            if isinstance(p, dict) and p.get("email")
        ]
        people = [p for p in people if p.lower() != own]
        rows = []
        if people:
            rows = list(self._meetings(None, None, people, within(past_meetings, 10)))
        past = []
        for row in rows:
            answer = self._tool("get_meeting", meeting_id=id_of(row, "meeting_id"))
            summary = answer.get("summary") if isinstance(answer, dict) else None
            past.append(compact({**self._headline(row), "summary": summary}))
        return ok({"meeting": local(event), "past_meetings": past})

    def open_calendar_link(self, url: str) -> Result:
        return ok(local(self._tool("resolve_calendar_link", url=url)))

    # ── tasks ────────────────────────────────────────────────────────

    def _task_inputs(self, tool: str, **given: Any) -> Dict[str, Any]:
        """Wispr Flow does not publish the inputs of its task tools, so they
        are matched with the tool's own list."""
        schema = (self._hosted.known().get(tool) or {}).get("inputSchema") or {}
        fields = schema.get("properties") or {}
        names = {
            "task_id": ("task_id", "id"),
            "words": ("query", "search", "text"),
            "title": ("title", "text", "task", "name", "content", "description"),
            "details": ("description", "notes", "details", "body", "content"),
            "due": ("due_date", "due", "due_at", "deadline"),
            "done": ("completed", "is_completed", "done", "is_done", "status", "state"),
            "limit": ("limit",),
            "page": ("cursor",),
        }
        out: Dict[str, Any] = {}
        for key, value in given.items():
            if value is None or value == "":
                continue
            place = next((n for n in names[key] if n in fields and n not in out), None)
            if place is None:
                if key in ("limit", "page", "details") and fields:
                    if key == "details" and out.get("title"):
                        out["title"] = f"{out['title']}\n{value}"
                    continue
                if fields:
                    raise ValueError(
                        f"Wispr Flow's {tool} takes {', '.join(fields)}. Use "
                        "call_wispr_flow_tool with these inputs."
                    )
                place = names[key][0]
            if place in ("status", "state"):
                words = ("done", "completed", "complete") if value else ("open", "todo")
                known = (fields.get(place) or {}).get("enum") or [words[0]]
                value = next(
                    (k for k in known if any(w in str(k).lower() for w in words)),
                    known[-1] if value else known[0],
                )
            out[place] = value
        return out

    def _task_tool(self, tool: str, safe: bool, **given: Any) -> Any:
        self._require(tool)
        return self._tool(tool, safe, **self._task_inputs(tool, **given))

    def _require(self, tool: str) -> None:
        self._load()
        if self._cred.kind == "oauth" and tool not in self._hosted.known():
            raise ValueError(
                "Wispr Flow does not offer tasks for this account (yet). They are part "
                "of Notetaker."
            )

    def search_tasks(
        self, words: Optional[str] = None, limit: int = 25, page: Optional[str] = None
    ) -> Result:
        size = within(limit, 200)
        answer = self._task_tool(
            "search_tasks", True, words=words, limit=size, page=page
        )
        return ok(local(answer))

    def get_task(self, task_id: str) -> Result:
        return ok(local(self._task_tool("get_task", True, task_id=task_id)))

    def add_tasks(self, tasks: List[Dict[str, Any]]) -> Result:
        """``[{"title": ..., "details": ..., "due": "2027-01-15"}]``."""
        if not tasks:
            raise ValueError("Give at least one task.")
        if not all(isinstance(t, dict) and t.get("title") for t in tasks):
            raise ValueError("Every task needs a title.")
        made = [
            self._task_tool(
                "add_task",
                False,
                title=t["title"],
                details=t.get("details"),
                due=t.get("due"),
            )
            for t in tasks
        ]
        return ok({"added": local(made)})

    def update_task(
        self,
        task_id: str,
        title: Optional[str] = None,
        details: Optional[str] = None,
        due: Optional[str] = None,
        done: Optional[bool] = None,
    ) -> Result:
        given = {"title": title, "details": details, "due": due, "done": done}
        if all(v is None for v in given.values()):
            raise ValueError("Give at least one thing to change.")
        answer = self._task_tool("update_task", False, task_id=task_id, **given)
        return ok(local(answer))

    # ── speech to text ───────────────────────────────────────────────

    def _dictate(self, sound: bytes, languages: Any, context: Dict[str, Any]) -> Dict:
        cred = self._load()
        if cred.kind == "oauth":
            raise ValueError(
                "Turning audio into text needs an API key from platform.wisprflow.ai. "
                "Connect Wispr Flow a second time with the key, and use that account."
            )
        body = {
            "audio": base64.b64encode(sound).decode("ascii"),
            "language": list(languages or []),
            "context": context,
        }
        return self._call("POST", DICTATION, json=body, timeout=180.0)

    def check_key(self) -> None:
        """Raises when the key is wrong. A request without sound costs
        nothing: Wispr Flow refuses it after it has checked the key."""
        try:
            body = {"audio": "", "language": ["en"], "context": {}}
            self._call("POST", DICTATION, json=body)
        except ApiError as e:
            if e.status not in (400, 422):
                raise

    def check_dictation(self) -> Result:
        if self._load().kind == "oauth":
            return ok(
                {"ready": False, "why": "This account has no API key for dictation."}
            )
        self.check_key()
        return ok({"ready": True})

    def _text_of(
        self,
        file: str,
        languages: Optional[List[str]],
        names: Optional[List[str]],
        style: str,
        speaker: Optional[str],
        about: Optional[str],
    ) -> Tuple[str, str]:
        """The text and the language of one recording."""
        if style not in ("other", "email", "ai"):
            raise ValueError("style is other, email or ai.")
        first, _space, last = str(speaker or "").strip().partition(" ")
        said, language = "", ""
        for sound in load(file):
            context = clean(
                {
                    "app": {"type": style},
                    "dictionary_context": names or None,
                    "user_first_name": first,
                    "user_last_name": last,
                    "content_text": about,
                    "textbox_contents": {"before_text": said[-1000:]} if said else None,
                }
            )
            answer = self._dictate(sound, languages, context)
            said = f"{said} {text(answer.get('text'))}".strip()
            language = language or text(answer.get("detected_language"))
        return said, language

    def transcribe(
        self,
        file: str,
        languages: Optional[List[str]] = None,
        names: Optional[List[str]] = None,
        style: str = "other",
        speaker: Optional[str] = None,
        about: Optional[str] = None,
        save_to: Optional[str] = None,
    ) -> Result:
        said, language = self._text_of(file, languages, names, style, speaker, about)
        out = compact({"text": said, "language": language})
        if save_to:
            called = f"{Path(file).stem}.txt"
            out["file"] = save_file(save_to, called, (said + "\n").encode("utf-8"))
        return ok(out)

    def transcribe_folder(
        self,
        folder: str,
        languages: Optional[List[str]] = None,
        names: Optional[List[str]] = None,
        style: str = "other",
    ) -> Result:
        """Every recording of a folder, each into a text file beside it. The
        ones that have a text file already are left out."""
        place = Path(folder).expanduser()
        if not place.is_dir():
            raise ValueError(f"There is no folder {place}.")
        files = sorted(f for f in place.iterdir() if f.suffix.lower() in SOUNDS)
        if not files:
            raise ValueError(f"There are no recordings in {place}.")
        done, failed, skipped = [], {}, 0
        for file in files[:50]:
            if file.with_suffix(".txt").exists():
                skipped += 1
                continue
            try:
                said, _lang = self._text_of(
                    str(file), languages, names, style, None, None
                )
            except ApiError as e:
                if e.status in (401, 402, 403):
                    raise  # it would be the same for every file
                failed[file.name] = str(e)
                continue
            except ValueError as e:
                failed[file.name] = str(e)
                continue
            data = (said + "\n").encode("utf-8")
            done.append(save_file(str(place), f"{file.stem}.txt", data))
        more = max(len(files) - 50, 0)
        return ok(
            compact(
                {
                    "files": done,
                    "had_text_already": skipped or None,
                    "failed": failed,
                    "not_read_yet": more or None,
                }
            )
        )
