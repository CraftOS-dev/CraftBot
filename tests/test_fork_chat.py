"""A fork is a session of its own that starts as a copy of a chat before one
user message: what the chat shows, what the agent knows, and the files."""

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_core.core.event_stream.event import Event, EventRecord, EventType
from agent_core.core.session import MAIN_SESSION_ID
from app.agent_base import AgentBase
from app.event_stream import EventStreamManager
from app.session.session_manager import SessionManager
from app.session import fork
from app.usage import action_storage, chat_storage, session_storage
from app.usage.action_storage import ActionStorage, StoredActionItem
from app.usage.chat_storage import ChatStorage, StoredChatMessage, _ui_session_key
from app.usage.session_storage import SessionStorage

T0 = time.time() - 1000


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setattr("app.session.session_manager.AGENT_WORKSPACE_ROOT", tmp_path)
    monkeypatch.setattr(
        chat_storage, "_chat_storage", ChatStorage(str(tmp_path / "chat.db"))
    )
    monkeypatch.setattr(
        action_storage, "_action_storage", ActionStorage(str(tmp_path / "actions.db"))
    )
    monkeypatch.setattr(
        session_storage,
        "_session_storage",
        SessionStorage(str(tmp_path / "sessions.db")),
    )
    streams = EventStreamManager(llm=None)
    fake = SimpleNamespace(
        event_stream_manager=streams,
        session_manager=SessionManager(event_stream_manager=streams),
        deleted=[],
    )
    fake.create_chat_session = AgentBase.create_chat_session.__get__(fake)
    fake.fork_session = AgentBase.fork_session.__get__(fake)

    async def delete_session(session_id):
        fake.deleted.append(session_id)

    fake.delete_session = delete_session
    fake.session_manager.ensure_main()
    return fake


def _record(at, kind, text, **fields):
    ts = datetime.fromtimestamp(T0 + at, timezone.utc)
    event = Event(
        message=text, kind="k", severity="INFO", ts=ts, event_type=kind, **fields
    )
    return EventRecord(event=event, ts=ts)


def _say(session, message_id, at, style, text, **fields):
    chat_storage.get_chat_storage().insert_message(
        StoredChatMessage(
            message_id=message_id,
            sender=style,
            content=text,
            style=style,
            timestamp=T0 + at,
            session_id=session.id,
            **fields,
        )
    )


@pytest.fixture
def chat(agent):
    """Two rounds: a question, a step and an answer each."""
    session = agent.create_chat_session(title="Trip plan")
    folder = Path(session.workspace_dir)
    (folder / "plan.md").write_text("day 1")
    (folder / "sub").mkdir()
    (folder / "sub" / "map.txt").write_text("map")
    (folder / "EVENT_UNPROCESSED.md").write_text("for memory")
    plan = str(folder / "plan.md")
    stream = agent.event_stream_manager.get_stream_by_id(session.id)
    stream.restore(
        f"Earlier: wrote {plan}",
        [
            _record(1, EventType.USER_MESSAGE, "plan a trip"),
            _record(2, EventType.ACTION_START, "write", action_id="a1"),
            _record(3, EventType.ACTION_END, f"wrote {plan}", action_id="a1"),
            _record(4, EventType.ACTION_START, "send", action_id="a2"),
            _record(5, EventType.AGENT_MESSAGE, "first answer", action_id="a2"),
            _record(5.5, EventType.ACTION_END, "sent", action_id="a2"),
            _record(6, EventType.ACTION_START, "late step", action_id="a3"),
            _record(7.2, EventType.USER_MESSAGE, "add a museum"),
            _record(8, EventType.AGENT_MESSAGE, "second answer"),
        ],
    )
    _say(session, "m1", 1, "user", "plan a trip")
    _say(
        session,
        "m2",
        5.1,
        "agent",
        f"first answer, see {plan}",
        attachments=[{"name": "plan.md", "path": plan, "type": "text/markdown"}],
    )
    _say(session, "m3", 7, "user", "add a museum")
    _say(session, "m4", 8.1, "agent", "second answer")
    items = action_storage.get_action_storage()
    for item_id, at, status in (
        ("s1", 2, "completed"),
        ("s2", 7.5, "completed"),
        ("s3", 7.6, "running"),
    ):
        items.save_item(
            StoredActionItem(
                id=item_id,
                name="write_file",
                status=status,
                item_type="action",
                session_id=session.id,
                created_at=T0 + at,
                input_data={"path": plan},
            )
        )
    return session


def _texts(agent, session):
    stream = agent.event_stream_manager.get_stream_by_id(session.id)
    return [r.event.message for r in stream.tail_events]


def _messages(session):
    return chat_storage.get_chat_storage().get_recent_messages(session_id=session.id)


def _fork(agent, *args):
    return asyncio.run(agent.fork_session(*args))


def test_a_fork_holds_the_chat_before_the_message(agent, chat):
    copy = _fork(agent, chat.id, "m3")
    assert copy.id != chat.id and copy.type == "chat"
    assert "Trip plan" in copy.title and copy.title != chat.title
    assert [m.content.split(",")[0] for m in _messages(copy)] == [
        "plan a trip",
        "first answer",
    ]
    texts = _texts(agent, copy)
    # The whole turn before the message comes along, and nothing of its own.
    assert texts[:-1][-3:] == ["first answer", "sent", "late step"]
    assert "add a museum" not in texts and "second answer" not in texts
    assert texts[-1] == fork._NOTICE
    items = action_storage.get_action_storage().get_items(copy.id, 10)
    assert len(items) == 1 and items[0].status == "completed"


def test_a_fork_works_on_its_own_files(agent, chat):
    copy = _fork(agent, chat.id, "m3")
    source, target = Path(chat.workspace_dir), Path(copy.workspace_dir)
    assert (target / "plan.md").read_text() == "day 1"
    assert (target / "sub" / "map.txt").read_text() == "map"
    assert not (target / "EVENT_UNPROCESSED.md").exists()
    stream = agent.event_stream_manager.get_stream_by_id(copy.id)
    everything = [
        stream.head_summary,
        *_texts(agent, copy),
        *(m.content for m in _messages(copy)),
        *(str(m.attachments) for m in _messages(copy)),
        *(
            str(i.input_data)
            for i in action_storage.get_action_storage().get_items(copy.id, 10)
        ),
    ]
    assert not [text for text in everything if chat.id in text]
    assert f"wrote {target / 'plan.md'}" in _texts(agent, copy)
    assert _messages(copy)[1].attachments[0]["path"] == str(target / "plan.md")
    (target / "plan.md").write_text("changed")
    assert (source / "plan.md").read_text() == "day 1"


def test_the_original_stays_as_it_was(agent, chat):
    before = (_texts(agent, chat), [m.to_dict() for m in _messages(chat)])
    copy = _fork(agent, chat.id, "m3")
    agent.event_stream_manager.get_stream_by_id(copy.id).tail_events[
        0
    ].event.message = "x"
    assert (_texts(agent, chat), [m.to_dict() for m in _messages(chat)]) == before


def test_without_a_message_everything_is_copied(agent, chat):
    copy = _fork(agent, chat.id)
    assert len(_messages(copy)) == 4
    assert "second answer" in _texts(agent, copy)
    assert len(action_storage.get_action_storage().get_items(copy.id, 10)) == 2


def test_a_message_whose_events_were_folded(agent, chat):
    """The summary also tells what came later, so the context is rebuilt from
    the messages."""
    stream = agent.event_stream_manager.get_stream_by_id(chat.id)
    stream.restore("Summary of both rounds", stream.tail_events[-1:])
    copy = _fork(agent, chat.id, "m3")
    forked = agent.event_stream_manager.get_stream_by_id(copy.id)
    assert forked.head_summary is None
    texts = _texts(agent, copy)
    assert texts[0] == "plan a trip" and texts[1].startswith("first answer")
    assert len(texts) == 3
    assert "[Attachment: " in texts[1] and "museum" not in "".join(texts)


def test_a_summary_of_what_came_before_is_kept(agent, chat):
    stream = agent.event_stream_manager.get_stream_by_id(chat.id)
    stream.restore("Summary of the first round", stream.tail_events[-2:])
    copy = _fork(agent, chat.id, "m3")
    forked = agent.event_stream_manager.get_stream_by_id(copy.id)
    assert forked.head_summary == "Summary of the first round"
    assert _texts(agent, copy) == [fork._NOTICE]


def test_images_of_generated_views_are_copied(agent, chat):
    store = chat_storage.get_chat_storage()
    paths = store.store_ui_images(chat.id, "view", {"a.png": (b"png", "png")})
    _say(chat, "m0", 3, "agent", "a view", ui_artifact={"id": "view", "images": paths})
    copy = _fork(agent, chat.id, "m3")
    shown = next(m for m in _messages(copy) if m.ui_artifact)
    path = shown.ui_artifact["images"]["a.png"]
    assert path.startswith(_ui_session_key(copy.id))
    store.clear_messages(chat.id)
    assert store.ui_image_file(path).read_bytes() == b"png"


def test_main_becomes_an_ordinary_chat(agent):
    main = agent.session_manager.get(MAIN_SESSION_ID)
    folder = Path(main.workspace_dir)
    (folder / "a.txt").write_text("x")
    agent.event_stream_manager.get_stream_by_id(main.id).restore(
        None,
        [_record(1, EventType.AGENT_MESSAGE, f"saved {folder / 'a.txt'}; main idea")],
    )
    _say(main, "m1", 1.1, "agent", "hello")
    _say(main, "m2", 2, "user", "and now?")
    copy = _fork(agent, main.id, "m2")
    assert copy.type == "chat" and copy.title == "New chat"
    assert _texts(agent, copy)[0] == (
        f"saved {Path(copy.workspace_dir) / 'a.txt'}; main idea"
    )


def test_the_copied_events_do_not_appear_as_new_messages(agent, chat):
    from app.ui_layer.controller.event_cursor import EventStreamCursors
    from app.ui_layer.controller.ui_controller import UIController
    from app.ui_layer.state.store import UIStateStore

    emitted = []
    controller = object.__new__(UIController)
    controller._agent = agent
    controller._cursors = EventStreamCursors()
    controller._state_store = UIStateStore()
    controller._event_bus = SimpleNamespace(emit=emitted.append)

    copy = asyncio.run(agent.fork_session(chat.id))
    stream = agent.event_stream_manager.get_stream_by_id(copy.id)
    controller.skip_events(copy.id)
    controller._drain_stream(copy.id, stream, controller._cursors)
    assert emitted == []
    # A fold gives the stream a new list, which is read from the start.
    stream.tail_events = [
        EventRecord.from_dict(record.to_dict()) for record in stream.tail_events
    ]
    controller._drain_stream(copy.id, stream, controller._cursors)
    assert emitted == []
    # What is said in the fork itself does appear.
    stream.tail_events.append(_record(2000, EventType.AGENT_MESSAGE, "And now?"))
    controller._drain_stream(copy.id, stream, controller._cursors)
    assert len(emitted) == 1


def test_unknown_chats_and_messages_are_refused(agent, chat):
    count = len(agent.session_manager.sessions)
    assert _fork(agent, "nope") is None
    assert _fork(agent, chat.id, "nope") is None
    # Only the user's own messages are a place to go back to.
    assert _fork(agent, chat.id, "m2") is None
    assert len(agent.session_manager.sessions) == count


def test_a_failed_copy_leaves_no_half_session(agent, chat, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(fork, "copy_history", fail)
    with pytest.raises(OSError):
        _fork(agent, chat.id, "m3")
    assert len(agent.deleted) == 1


@pytest.mark.parametrize("separator", ["/", "\\", "\\\\", "\\\\\\\\"])
def test_only_the_session_folder_is_renamed(separator):
    rewrite = fork.path_rewriter("main", "abc123")
    assert rewrite(f"x{separator}sessions{separator}main{separator}f") == (
        f"x{separator}sessions{separator}abc123{separator}f"
    )
    for same in ("main road", "sessions/mainly", "src/main/f", "sessions/main-2"):
        assert rewrite(same) == same


def test_the_first_message_gives_an_empty_chat(agent, chat):
    copy = _fork(agent, chat.id, "m1")
    assert _messages(copy) == [] and _texts(agent, copy) == [fork._NOTICE]


def test_a_message_sent_while_the_agent_worked(agent, chat):
    """It waited for the end of the turn before it: that answer is part of
    what came before, other messages that waited longer are not."""
    stream = agent.event_stream_manager.get_stream_by_id(chat.id)
    stream.restore(
        None,
        [
            _record(1.1, EventType.USER_MESSAGE, "plan a trip"),
            _record(20, EventType.AGENT_MESSAGE, "a slow answer"),
            _record(21, EventType.USER_MESSAGE, "yes, and a hotel"),
            _record(22, EventType.USER_MESSAGE, "and a car"),
        ],
    )
    chat_storage.get_chat_storage().clear_messages(chat.id)
    _say(chat, "q1", 1, "user", "plan a trip")
    _say(chat, "q2", 10, "user", "yes, and a hotel")
    _say(chat, "q3", 11, "user", "and a car")
    _say(chat, "q4", 20.1, "agent", "a slow answer")
    copy = _fork(agent, chat.id, "q2")
    assert [m.content for m in _messages(copy)] == ["plan a trip", "a slow answer"]
    assert _texts(agent, copy)[:-1] == ["plan a trip", "a slow answer"]


def test_a_fork_knows_the_chat_it_came_from(agent, chat):
    copy = _fork(agent, chat.id, "m3")
    stored = type(copy).from_dict(copy.to_dict())
    assert stored.forked_from == chat.id
    # What was copied is older than the fork, what is said in it is not.
    assert max(m.timestamp for m in _messages(copy)) < stored.forked_at <= time.time()
    assert chat.forked_from is None
    # Started over, it holds nothing of that chat any more.
    agent.session_manager.clear_session(copy.id)
    assert copy.forked_from is None


def test_an_empty_chat_has_nothing_to_fork(agent):
    empty = agent.create_chat_session(title="New chat")
    count = len(agent.session_manager.sessions)
    assert _fork(agent, empty.id) is None
    assert len(agent.session_manager.sessions) == count


@pytest.mark.parametrize(
    ("busy", "forked", "said"),
    [
        (True, True, "still working"),
        (False, False, "nothing to fork"),
        (False, True, ""),
    ],
)
def test_the_command_says_why_it_did_not_fork(busy, forked, said):
    from app.ui_layer.commands.builtin.fork import ForkCommand

    asked, shown = [], []

    async def fork_session(session_id):
        asked.append(session_id)
        return forked

    command = ForkCommand(
        SimpleNamespace(
            agent=SimpleNamespace(busy_sessions={"c1"} if busy else {"other"}),
            active_adapter=SimpleNamespace(fork_session=fork_session),
        )
    )
    command.emit_message = lambda message, *kind, session_id: shown.append(
        (message, kind)
    )
    asyncio.run(command.execute([], session_id="c1"))
    assert asked == ([] if busy else ["c1"])
    # An ordinary message, never an error box.
    assert len(shown) == bool(said) and all(said in m and not k for m, k in shown)
