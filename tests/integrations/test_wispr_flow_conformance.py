"""Wispr Flow provider conformance + client tests.

No network: httpx runs against a mock transport with a stand-in for the
hosted server that knows the published inputs of its tools. What is real:
putting long texts together, searching transcripts, next steps, task inputs,
audio conversion and cutting.
"""

from __future__ import annotations

import base64
import io
import json
import math
import wave
from array import array

import httpx
import pytest

import craftos_integrations.providers.wispr_flow._audio as audio
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.wispr_flow import WisprFlowProvider
from craftos_integrations.providers.wispr_flow.client import (
    DICTATION,
    HOSTED,
    claims_of,
    local,
    moment,
    steps_in,
)

from ._fake_api import FakeApi, check_inputs, error
from .conformance import ProviderConformance

TOKEN = (
    "h." + base64.urlsafe_b64encode(b'{"sub": "user_1"}').decode().rstrip("=") + ".s"
)
CRED = {"kind": "oauth", "access_token": TOKEN, "user_id": "user_1", "name": "Ada"}
KEY = {"kind": "token", "access_token": "fl-1"}
VIEW = {"view_content", "view_transcript"}
PEOPLE = {
    "query",
    "since",
    "until",
    "limit",
    "cursor",
    "attendee_emails",
    "attendee_match",
}
# The published inputs; the task tools publish theirs only in the tool list.
INPUTS = {
    "get_account_info": set(),
    "get_calendar_event": {"calendar_id"},
    "get_meeting": {"meeting_id", *VIEW},
    "get_meeting_by_calendar_id": {"calendar_id", *VIEW},
    "get_meeting_participants_enriched": {"meeting_id"},
    "get_scratchpad_note": {"note_id", "view_content"},
    "get_upcoming_meeting": {"calendar_id", "include_preread"},
    "list_meeting_series": {"meeting_id", "limit", "cursor"},
    "list_upcoming_meetings": {"window_hours", "limit", "cursor"},
    "resolve_calendar_link": {"url"},
    "resolve_share_link": {"url", "view_transcript"},
    "search_calendar_events": PEOPLE,
    "search_meetings": {*PEOPLE, "field"},
    "search_scratchpad_notes": {"query", "limit", "cursor"},
    "search_tasks": {"query", "limit", "cursor"},
    "get_task": {"task_id"},
    "add_task": {"title", "due_date"},
    "update_task": {"task_id", "title", "due_date", "status"},
}


class Hosted:
    """The hosted server: ``answers[tool]`` is a value or a function of the
    inputs. An input that a tool does not have is refused."""

    def __init__(self, api) -> None:
        self.answers = {name: {} for name in INPUTS}
        self.answers["get_account_info"] = {"name": "Ada", "aliases": ["A. L."]}
        self.schemas = {
            n: {i: {"type": "string"} for i in s} for n, s in INPUTS.items()
        }
        self.schemas["update_task"]["status"] = {"enum": ["todo", "completed"]}
        self.asked = []
        api.on("POST", HOSTED, self)

    def __call__(self, request):
        body = json.loads(request.content)
        method, params = body["method"], body.get("params") or {}
        if method == "notifications/initialized":
            return httpx.Response(202)
        result = {}
        if method == "tools/list":
            result["tools"] = [
                {"name": n, "inputSchema": {"properties": s}}
                for n, s in self.schemas.items()
                if n in self.answers
            ]
        if method == "tools/call":
            name, given = params["name"], params["arguments"]
            self.asked.append((name, given))
            answer = self.answers.get(name)
            if answer is None:
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": "Unknown tool"}],
                }
            else:
                assert set(given) <= set(self.schemas[name]), (name, given)
                answer = answer(given) if callable(answer) else answer
                result["content"] = [{"type": "text", "text": json.dumps(answer)}]
        return {"jsonrpc": "2.0", "id": body["id"], "result": result}


@pytest.fixture
def api(monkeypatch):
    return FakeApi(monkeypatch)


@pytest.fixture
def hosted(api):
    return Hosted(api)


@pytest.fixture
def wispr(hosted):
    return WisprFlowProvider().build_client(dict(CRED), lambda _c: None)


@pytest.fixture
def dictation(api):
    return WisprFlowProvider().build_client(dict(KEY), lambda _c: None)


class TestWisprFlowConformance(ProviderConformance):
    provider = WisprFlowProvider()
    credential_fixtures = [CRED, KEY, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(WisprFlowProvider())


def test_every_tool_gets_inputs_it_knows(hosted, wispr, tmp_path):
    """The stand-in refuses anything else."""
    hosted.answers["get_scratchpad_note"] = {"title": "N", "content": "text"}
    provider = WisprFlowProvider()
    for op in provider.operations():
        if "wispr_flow_dictation" in op.tags or op.name == "call_wispr_flow_tool":
            continue
        given = {k: s["example"] for k, s in op.input_schema.items()}
        given.update({"folder": str(tmp_path)} if "folder" in given else {})
        import asyncio

        result = asyncio.run(op.fn(wispr, given))
        missing = "no transcript" in str(result.get("message"))
        assert result["status"] == "success" or missing, (op.name, result)
    assert {name for name, _given in hosted.asked} == set(INPUTS)


def test_both_ways_to_connect():
    assert provider_metadata(WisprFlowProvider())["auth_type"] == "both"
    provider = WisprFlowProvider()
    assert (
        provider.identity_of(KEY).startswith("key:")
        and provider.identity_of(CRED) == "user_1"
    )
    assert provider.default_alias(KEY) == "Speech to text"
    assert provider.identity_of({"kind": "oauth", "access_token": "x"}) is None


def test_a_key_is_checked_without_sound(api):
    provider = WisprFlowProvider()
    api.on("POST", DICTATION, error(400, {"detail": "No audio data provided!"}))
    good, message, credential = provider.verify_token({"api_key": "fl-1"})
    assert good and message == "Wispr Flow connected: Speech to text"
    assert credential["access_token"] == "fl-1" and api.json()["audio"] == ""
    api.on("POST", DICTATION, error(401, {"detail": "Invalid API key format."}))
    assert "did not accept the API key" in provider.verify_token({"api_key": "x"})[1]


def test_who_signed_in(wispr):
    credential = {"kind": "oauth", "access_token": TOKEN}
    WisprFlowProvider()._who(wispr, credential)
    assert credential["user_id"] == "user_1" and credential["name"] == "Ada"
    assert claims_of("no-jwt") == {}


def test_each_kind_of_account_says_what_it_lacks(wispr, dictation):
    with pytest.raises(ValueError, match="need the Wispr Flow sign-in"):
        dictation.search_meetings()
    with pytest.raises(ValueError, match="needs an API key"):
        wispr._dictate(b"", [], {})
    assert wispr.check_dictation()["result"]["ready"] is False


def test_a_tool_the_account_lacks(hosted, wispr):
    del hosted.answers["search_scratchpad_notes"]
    del hosted.answers["search_tasks"]
    with pytest.raises(ValueError, match="does not offer this for the account"):
        wispr.search_notes()
    with pytest.raises(ValueError, match="does not offer tasks"):
        wispr.search_tasks()


# ── values ──────────────────────────────────────────────────────────────


def test_times():
    shown = local(
        {"start": "2026-12-01T10:00:00Z", "t": ["2026-12-01T10:00:00.5Z", "x"]}
    )
    assert shown["start"][-6] in "+-" and shown["t"][1] == "x"
    for fraction in ("", ".5", ".123", ".1234567"):
        assert local(f"2026-12-01T10:00:00{fraction}Z") == shown["start"]
    assert moment("2026-12-01")[:10] == "2026-12-01"
    assert moment("2026-12-01", end=True)[:10] == "2026-12-02"
    assert moment(None) is None
    with pytest.raises(ValueError, match="is not a date"):
        moment("yesterday")


def test_next_steps_of_a_summary():
    summary = (
        "## Overview\nWe talked.\n\n**Next steps:**\n- Ada sends it\n\n## Risks\n- None"
    )
    assert steps_in(summary) == "- Ada sends it"
    assert steps_in("## Overview\nNothing") == ""


# ── meetings ────────────────────────────────────────────────────────────


def in_parts(whole, field, size=10):
    """An answer that is cut, with a note where to read on."""

    def answer(given):
        view = given.get("view_transcript" if field == "transcript" else "view_content")
        if field == "transcript" and view is None:
            return {"title": "Sync"}
        at = (view or {}).get("start_char", 0)
        part, end = whole[at : at + size], at + size
        if end < len(whole):
            part += f"\n[truncated: continue with start_char={end}]"
        return {"title": "Sync", field: part}

    return answer


def test_a_long_transcript_is_put_together(hosted, wispr):
    whole = "Ada: one two three.\nBob: four five six.\nAda: done."
    hosted.answers["get_meeting"] = in_parts(whole, "transcript")
    assert wispr.get_transcript("m1")["result"]["transcript"] == whole
    assert len(hosted.asked) == 5
    hosted.answers["get_meeting"] = {"title": "Sync", "transcript": None}
    with pytest.raises(ValueError, match="no transcript"):
        wispr.get_transcript("m1")


def test_a_note_that_never_ends_stops(hosted, wispr):
    hosted.answers["get_scratchpad_note"] = {"content": "x\n[more at start_char=5]"}
    assert wispr.get_note("n1")["result"]["content"] == "xx\n[more at start_char=5]"
    assert len(hosted.asked) == 2


def test_words_in_what_was_said(hosted, wispr):
    hosted.answers["search_meetings"] = {
        "meetings": [
            {"meeting_id": "m1", "title": "A", "has_transcript": True},
            {"meeting_id": "m2", "title": "B", "has_transcript": True},
            {"meeting_id": "m3", "title": "C", "has_transcript": False},
        ],
        "has_more": False,
    }
    said = {"m1": "Ada: hello\nBob: the Export limit is 5\nAda: ok", "m2": "Ada: no"}
    hosted.answers["get_meeting"] = lambda given: {
        "transcript": said[given["meeting_id"]]
    }
    result = wispr.find_in_transcripts("export LIMIT", "2026-12-01")["result"]
    assert result["read"] == 2 and result["found"] == [
        {
            "meeting_id": "m1",
            "title": "A",
            "count": 1,
            "quotes": ["Ada: hello\nBob: the Export limit is 5\nAda: ok"],
        }
    ]


def test_action_items_and_stats_over_all_pages(hosted, wispr):
    pages = {
        None: {
            "meetings": [
                {
                    "id": "m1",
                    "title": "A",
                    "start": "2026-12-01T10:00:00Z",
                    "end": "2026-12-01T11:30:00Z",
                    "attendees": [{"name": "Bob"}],
                }
            ],
            "next_cursor": "c2",
        },
        "c2": {"meetings": [{"id": "m2", "title": "B", "attendees": ["Bob", "Eve"]}]},
    }
    hosted.answers["search_meetings"] = lambda given: pages[given.get("cursor")]
    hosted.answers["get_meeting"] = lambda given: {
        "summary": "# Next Steps\n- Send"
        if given["meeting_id"] == "m2"
        else "# Talk\nx"
    }
    items = wispr.list_action_items("2026-12-01")["result"]
    assert items["meetings_read"] == 2
    assert items["meetings"] == [
        {"meeting_id": "m2", "title": "B", "next_steps": "- Send"}
    ]
    stats = wispr.get_meeting_stats("2026-12-01")["result"]
    assert stats["meetings"] == 2 and stats["hours"] == 1.5
    assert stats["people"] == {"Bob": 2, "Eve": 1}


def test_a_meeting_as_a_file(hosted, wispr, tmp_path):
    hosted.answers["get_meeting"] = {
        "title": "Price: talk",
        "summary": "Short",
        "content": "Notes",
        "transcript": "Ada: hi",
        "attendees": [{"name": "Ada"}],
    }
    saved = wispr.save_meeting("m1", str(tmp_path))["result"]["file"]
    assert saved.endswith("Price_ talk.md")
    words = open(saved, encoding="utf-8").read()
    assert words.startswith("# Price: talk\n\n- People: Ada\n\n## Summary\n\nShort")
    assert words.endswith("## Transcript\n\nAda: hi\n")


def test_people_with_their_contacts(hosted, wispr):
    hosted.answers["get_meeting_participants_enriched"] = {
        "participants": [{"contact_id": "c1"}]
    }
    assert "contacts" not in wispr.get_meeting_people("m1")["result"]
    hosted.schemas["get_participant_contacts"] = {"contact_ids": {}}
    hosted.answers["get_participant_contacts"] = {"contacts": [{"company": "Acme"}]}
    wispr._hosted.known(fresh=True)
    found = wispr.get_meeting_people("m1")["result"]
    assert found["contacts"]["contacts"][0]["company"] == "Acme"
    assert hosted.asked[-1] == ("get_participant_contacts", {"contact_ids": ["c1"]})


def test_the_next_meeting_with_what_came_before(hosted, wispr):
    wispr._cred.email = "ada@acme.com"
    with pytest.raises(ValueError, match="no meeting in the next 7 days"):
        wispr.prepare_meeting()
    people = [{"email": "Ada@acme.com"}, {"email": "bob@acme.com"}, "Eve"]
    event = {"calendar_id": "e1", "title": "Sync", "attendees": people}
    hosted.answers["list_upcoming_meetings"] = {"events": [event]}
    hosted.answers["search_meetings"] = {"meetings": [{"id": "m1", "title": "Old"}]}
    hosted.answers["get_meeting"] = {"summary": "We agreed."}
    found = wispr.prepare_meeting()["result"]
    assert found["past_meetings"] == [
        {"meeting_id": "m1", "title": "Old", "summary": "We agreed."}
    ]
    asked = dict(hosted.asked)["search_meetings"]
    assert asked["attendee_emails"] == ["bob@acme.com"] and asked["limit"] == 3


# ── tasks ───────────────────────────────────────────────────────────────


def test_task_inputs_follow_the_tool(hosted, wispr):
    wispr.add_tasks([{"title": "Send", "details": "The quote", "due": "2027-01-15"}])
    # This server has no field for details, so they join the title.
    assert hosted.asked[-1] == (
        "add_task",
        {"title": "Send\nThe quote", "due_date": "2027-01-15"},
    )
    wispr.update_task("t1", done=True)
    assert hosted.asked[-1] == ("update_task", {"task_id": "t1", "status": "completed"})
    wispr.update_task("t1", done=False)
    assert hosted.asked[-1][1]["status"] == "todo"
    hosted.schemas["update_task"] = {"task_id": {}, "is_done": {"type": "boolean"}}
    wispr._hosted.known(fresh=True)
    wispr.update_task("t1", done=True)
    assert hosted.asked[-1][1] == {"task_id": "t1", "is_done": True}
    with pytest.raises(ValueError, match="takes task_id, is_done"):
        wispr.update_task("t1", due="2027-01-01")
    with pytest.raises(ValueError, match="needs a title"):
        wispr.add_tasks([{"details": "x"}])


# ── speech to text ──────────────────────────────────────────────────────


def sound(path, seconds=1.0, rate=16000, channels=1, width=2, tone=440):
    """A tone as a WAV file."""
    top = (1 << (8 * width - 1)) - 1
    frames = bytearray()
    for n in range(int(seconds * rate)):
        value = int(top * 0.5 * math.sin(2 * math.pi * tone * n / rate))
        one = (
            (value + 128).to_bytes(1, "little")
            if width == 1
            else value.to_bytes(width, "little", signed=True)
        )
        frames += one * channels
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        out.writeframes(bytes(frames))
    return str(path)


def read(data):
    with wave.open(io.BytesIO(data)) as found:
        samples = array("h", found.readframes(found.getnframes()))
        return found.getframerate(), found.getnchannels(), found.getsampwidth(), samples


def crossings(samples):
    return sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b)


@pytest.mark.parametrize(
    "rate, channels, width",
    [(16000, 1, 2), (44100, 2, 2), (48000, 1, 3), (8000, 1, 1), (22050, 2, 4)],
)
def test_any_wav_becomes_what_wispr_flow_takes(tmp_path, rate, channels, width):
    file = sound(tmp_path / "a.wav", 0.5, rate, channels, width)
    [part] = audio.load(file)
    found_rate, found_channels, found_width, samples = read(part)
    assert (found_rate, found_channels, found_width) == (16000, 1, 2)
    assert abs(len(samples) - 8000) < 20
    # The tone is still the same tone, at the same loudness.
    assert abs(crossings(samples) - 220) <= 2
    assert 14000 < max(samples) < 17500


def test_long_recordings_are_cut_where_it_is_quiet(monkeypatch):
    monkeypatch.setattr(audio, "MOST_SECONDS", 30)
    loud, quiet = array("h", [9000] * 16000), array("h", [0] * 16000)
    samples = array("h")
    for second in range(70):
        samples += quiet if second in (22, 45) else loud
    parts = audio._cut(samples)
    assert sum(map(len, parts)) == len(samples)
    assert all(len(p) <= 30 * 16000 for p in parts)
    assert 22 * 16000 < len(parts[0]) < 23 * 16000
    assert 45 * 16000 < len(parts[0]) + len(parts[1]) < 46 * 16000


def test_other_formats_need_ffmpeg(tmp_path, monkeypatch):
    memo = tmp_path / "memo.m4a"
    memo.write_bytes(b"not a wav file")
    monkeypatch.setattr(audio.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="need ffmpeg"):
        audio.load(str(memo))
    with pytest.raises(ValueError, match="There is no file"):
        audio.load(str(tmp_path / "none.wav"))
    with pytest.raises(ValueError, match="holds no sound"):
        audio.load(sound(tmp_path / "short.wav", 0.01))


def test_parts_know_what_was_said_before(api, dictation, tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "MOST_SECONDS", 2)
    monkeypatch.setattr(audio, "_LOOK_BACK", 1)
    file = sound(tmp_path / "memo.wav", 3)
    words = iter(["Hello there.", "Goodbye."])
    api.on(
        "POST", DICTATION, lambda r: {"text": next(words), "detected_language": "en"}
    )
    result = dictation.transcribe(
        file,
        ["en"],
        names=["CraftBot"],
        style="email",
        speaker="Ada King",
        save_to=str(tmp_path),
    )["result"]
    assert result["text"] == "Hello there. Goodbye." and result["language"] == "en"
    assert open(result["file"], encoding="utf-8").read() == "Hello there. Goodbye.\n"
    first, second = api.json(0), api.json(1)
    assert first["language"] == ["en"] and first["context"] == {
        "app": {"type": "email"},
        "dictionary_context": ["CraftBot"],
        "user_first_name": "Ada",
        "user_last_name": "King",
    }
    assert second["context"]["textbox_contents"] == {"before_text": "Hello there."}
    assert read(base64.b64decode(first["audio"]))[0] == 16000


def test_a_folder_leaves_out_what_is_done(api, dictation, tmp_path):
    sound(tmp_path / "a.wav", 0.2)
    sound(tmp_path / "b.wav", 0.2)
    (tmp_path / "b.txt").write_text("done")
    (tmp_path / "c.wav").write_bytes(b"RIFFxxxxWAVEbroken")
    api.on("POST", DICTATION, {"text": "Hi"})
    result = dictation.transcribe_folder(str(tmp_path))["result"]
    assert [f.replace("\\", "/").rsplit("/", 1)[1] for f in result["files"]] == [
        "a.txt"
    ]
    assert result["had_text_already"] == 1 and list(result["failed"]) == ["c.wav"]
    api.on("POST", DICTATION, error(401, {"detail": "Invalid"}))
    (tmp_path / "a.txt").unlink()
    with pytest.raises(ValueError, match="Reconnect Wispr Flow"):
        dictation.transcribe_folder(str(tmp_path))
