"""Wispr Flow operations: schemas over WisprFlowClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Past dictations, the personal dictionary, snippets and styles: Wispr Flow
  opens them to nobody but its own apps.
- Recording, deleting and sharing meetings, and writing notes: the hosted
  server only reads them.
- The keys and tokens of the developer platform and of organizations:
  administration a person does.
- Live dictation from the microphone: that is what Wispr Flow's own app does.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_MEETING = _p("string", "meeting_id from a search.", "mtg_01HZX3", True)
_EVENT = _p("string", "calendar_id from a calendar action.", "evt_01HZX3", True)
_NOTE = _p("string", "Note id from the search.", "note_01HZX3", True)
_TASK = _p("string", "Task id from the search.", "task_01HZX3", True)
_LIMIT = _p("integer", "Results to return. Default 25.", 25)
_PAGE = _p("string", "next_cursor from the previous page.", "")
_SINCE = _p("string", "From this date or time.", "2026-12-01")
_UNTIL = _p("string", "Until this date (included) or time.", "2026-12-31")
_ATTENDEES = _p("array", "Emails of people who were there.", ["ada@acme.com"])
_ALL = _p("boolean", "All of them were there. Default false.", False)
_MOST = _p("integer", "Most meetings to read (max 60). Default 20.", 20)
_LANGUAGES = _p(
    "array", "Languages that may be spoken. One makes it exact.", ["en", "ja"]
)
_NAMES = _p("array", "Names and rare words, to spell them right.", ["CraftBot"])
_STYLE = _p("string", "other (default), email or ai (a prompt).", "email")

MEETINGS = "wispr_flow_meetings"
NOTES = "wispr_flow_notes"
CALENDAR = "wispr_flow_calendar"
TASKS = "wispr_flow_tasks"
DICTATION = "wispr_flow_dictation"
ACCOUNT = "wispr_flow_account"
MAIN = "wispr_flow"


def _meetings() -> List[Operation]:
    return [
        client_op(
            "search_wispr_flow_meetings",
            "search_meetings",
            description=(
                "List or find recorded meetings by words, days and people. It searches "
                "titles, summaries and notes, not transcripts."
            ),
            tags=(MEETINGS, MAIN),
            input_schema={
                "words": _p("string", "Words to look for.", "pricing"),
                "since": _SINCE,
                "until": _UNTIL,
                "attendees": _ATTENDEES,
                "all_attendees": _ALL,
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_wispr_flow_meeting",
            "get_meeting",
            description="Read a meeting's summary, notes, people and link.",
            tags=(MEETINGS, MAIN),
            input_schema={"meeting_id": _MEETING},
        ),
        client_op(
            "get_wispr_flow_transcript",
            "get_transcript",
            description="Read everything that was said in a meeting.",
            tags=(MEETINGS, MAIN),
            input_schema={"meeting_id": _MEETING},
        ),
        client_op(
            "find_in_wispr_flow_transcripts",
            "find_in_transcripts",
            description=(
                "Find words in what was said, in the meetings of a period, with the "
                "lines around them."
            ),
            tags=(MEETINGS, MAIN),
            input_schema={
                "words": _p(
                    "string", "All of these in one line.", "export limit", True
                ),
                "since": {**_SINCE, "required": True},
                "until": _UNTIL,
                "attendees": _ATTENDEES,
                "most_meetings": _MOST,
            },
        ),
        client_op(
            "list_wispr_flow_action_items",
            "list_action_items",
            description="Collect the next steps of all meetings of a period.",
            tags=(MEETINGS, MAIN),
            input_schema={
                "since": {**_SINCE, "required": True},
                "until": _UNTIL,
                "attendees": _ATTENDEES,
                "most_meetings": _MOST,
            },
        ),
        client_op(
            "get_wispr_flow_meeting_stats",
            "get_meeting_stats",
            description="Count the meetings of a period, their hours, days and people.",
            tags=(MEETINGS,),
            input_schema={
                "since": {**_SINCE, "required": True},
                "until": _UNTIL,
                "most_meetings": _p("integer", "Most to count. Default 500.", 500),
            },
        ),
        client_op(
            "list_wispr_flow_meeting_series",
            "list_meeting_series",
            description="List all recorded meetings of a recurring one.",
            tags=(MEETINGS,),
            input_schema={"meeting_id": _MEETING, "limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "get_wispr_flow_meeting_people",
            "get_meeting_people",
            description=(
                "See who was in a meeting, who spoke, their emails and which one is the "
                "user."
            ),
            tags=(MEETINGS,),
            input_schema={"meeting_id": _MEETING},
        ),
        client_op(
            "save_wispr_flow_meeting",
            "save_meeting",
            description="Save a meeting as a Markdown file: summary, notes, transcript.",
            tags=(MEETINGS,),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "meeting_id": _MEETING,
                "folder": _p("string", "Folder.", "C:/Users/me/Documents", True),
                "transcript": _p("boolean", "Default true.", True),
            },
        ),
        client_op(
            "open_wispr_flow_shared_link",
            "open_shared_link",
            description="Read a meeting note that someone shared by link.",
            tags=(MEETINGS,),
            input_schema={
                "url": _p(
                    "string", "The link.", "https://notes.wisprflow.ai/shared/abc", True
                ),
                "transcript": _p("boolean", "Also what was said.", False),
            },
        ),
    ]


def _notes() -> List[Operation]:
    return [
        client_op(
            "search_wispr_flow_notes",
            "search_notes",
            description="List or find the user's scratchpad notes.",
            tags=(NOTES, MAIN),
            input_schema={
                "words": _p("string", "Words to look for.", "hiring plan"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_wispr_flow_note",
            "get_note",
            description="Read a scratchpad note.",
            tags=(NOTES, MAIN),
            input_schema={"note_id": _NOTE},
        ),
        client_op(
            "save_wispr_flow_note",
            "save_note",
            description="Save a scratchpad note as a Markdown file.",
            tags=(NOTES,),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "note_id": _NOTE,
                "folder": _p("string", "Folder.", "C:/Users/me/Documents", True),
            },
        ),
    ]


def _calendar() -> List[Operation]:
    return [
        client_op(
            "list_wispr_flow_upcoming_meetings",
            "list_upcoming",
            description="List the coming meetings with Wispr Flow's briefings.",
            tags=(CALENDAR, MAIN),
            input_schema={
                "hours": _p("integer", "Hours ahead (max 168). Default 24.", 24),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "search_wispr_flow_events",
            "search_events",
            description="List or find calendar events by words, days and people.",
            tags=(CALENDAR, MAIN),
            input_schema={
                "words": _p("string", "Words in the title or text.", "review"),
                "since": _SINCE,
                "until": _UNTIL,
                "attendees": _ATTENDEES,
                "all_attendees": _ALL,
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_wispr_flow_event",
            "get_event",
            description="Get a calendar event with all its people.",
            tags=(CALENDAR,),
            input_schema={"calendar_id": _EVENT},
        ),
        client_op(
            "get_wispr_flow_briefing",
            "get_briefing",
            description="Get a coming meeting with the briefing for it.",
            tags=(CALENDAR, MAIN),
            input_schema={"calendar_id": _EVENT},
        ),
        client_op(
            "prepare_wispr_flow_meeting",
            "prepare_meeting",
            description=(
                "Prepare a meeting: its briefing, and the summaries of the last "
                "meetings with the same people. The next meeting when none is given."
            ),
            tags=(CALENDAR, MAIN),
            input_schema={
                "calendar_id": {**_EVENT, "required": False},
                "past_meetings": _p("integer", "How many (max 10). Default 3.", 3),
            },
        ),
        client_op(
            "get_wispr_flow_event_meeting",
            "get_event_meeting",
            description="Read the recorded meeting of a past calendar event.",
            tags=(CALENDAR,),
            input_schema={"calendar_id": _EVENT},
        ),
        client_op(
            "open_wispr_flow_calendar_link",
            "open_calendar_link",
            description="Find the event behind a calendar, Meet or Zoom link.",
            tags=(CALENDAR,),
            input_schema={
                "url": _p(
                    "string", "The link.", "https://meet.google.com/abc-defg", True
                )
            },
        ),
    ]


def _tasks() -> List[Operation]:
    return [
        client_op(
            "search_wispr_flow_tasks",
            "search_tasks",
            description="List or find the user's tasks in Wispr Flow.",
            tags=(TASKS, MAIN),
            input_schema={
                "words": _p("string", "Words to look for.", "quote"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_wispr_flow_task",
            "get_task",
            description="Read a task.",
            tags=(TASKS,),
            input_schema={"task_id": _TASK},
        ),
        client_op(
            "add_wispr_flow_tasks",
            "add_tasks",
            description="Add one or more tasks. Look for the same task first.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "tasks": _p(
                    "array",
                    "Tasks with title, and details and due when known.",
                    [{"title": "Send the quote", "due": "2027-01-15"}],
                    True,
                    "object",
                )
            },
        ),
        client_op(
            "update_wispr_flow_task",
            "update_task",
            description="Finish, reopen or change a task.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "task_id": _TASK,
                "done": _p("boolean", "true finishes, false reopens.", True),
                "title": _p("string", "New title.", "Send the new quote"),
                "details": _p("string", "New text.", "With the discount"),
                "due": _p("string", "Date.", "2027-01-20"),
            },
        ),
    ]


def _dictation() -> List[Operation]:
    return [
        client_op(
            "transcribe_audio_with_wispr_flow",
            "transcribe",
            description=(
                "Turn a recording into clean, formatted text. WAV of any kind; other "
                "formats need ffmpeg. Needs an API key and costs its owner credits."
            ),
            tags=(DICTATION, MAIN),
            parallelizable=False,
            local_paths=("file", "save_to"),
            input_schema={
                "file": _p("string", "Path.", "C:/Users/me/Music/memo.wav", True),
                "languages": _LANGUAGES,
                "names": _NAMES,
                "style": _STYLE,
                "speaker": _p("string", "Name of the speaker.", "Ada Lovelace"),
                "about": _p("string", "What it is about.", "A reply to a customer"),
                "save_to": _p("string", "Also save it in this folder.", "C:/Users/me"),
            },
        ),
        client_op(
            "transcribe_folder_with_wispr_flow",
            "transcribe_folder",
            description=(
                "Turn every recording of a folder into a text file beside it, 50 at "
                "most. Needs an API key and costs its owner credits."
            ),
            tags=(DICTATION,),
            parallelizable=False,
            local_paths=("folder",),
            input_schema={
                "folder": _p("string", "Folder.", "C:/Users/me/Memos", True),
                "languages": _LANGUAGES,
                "names": _NAMES,
                "style": _STYLE,
            },
        ),
        client_op(
            "check_wispr_flow_dictation",
            "check_dictation",
            description="See if this account can turn audio into text.",
            tags=(DICTATION,),
            input_schema={},
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_wispr_flow_account",
            "get_account",
            description="Who is connected, and the names they have in calendars.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_wispr_flow_tools",
            "list_tools",
            description=(
                "List everything Wispr Flow offers this account, also from the services "
                "connected inside Wispr Flow, such as Gmail, Slack and Notion."
            ),
            tags=(ACCOUNT,),
            input_schema={},
        ),
        client_op(
            "call_wispr_flow_tool",
            "call_tool",
            description=(
                "Use one of the listed tools that has no action of its own here. It may "
                "change something: ask first."
            ),
            tags=(ACCOUNT,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "name": _p("string", "Name from the list.", "get_account_info", True),
                "inputs": _p("object", "Inputs as the list names them.", {}),
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_meetings(),
        *_notes(),
        *_calendar(),
        *_tasks(),
        *_dictation(),
        *_account(),
    ]
