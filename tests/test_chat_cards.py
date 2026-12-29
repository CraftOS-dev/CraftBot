"""Cards the agent puts in the chat (send_message's ``card``): what a card may
hold, what a button may do, and that a press acts once, as the user saw it."""

import asyncio
import json
from types import FunctionType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agent_core.core.event_stream.event import EventType
from app import chat_cards
from app.chat_card_press import outcome, press
from app.chat_cards import Account, ActionInfo, button_inputs, card_text, filled, make_card, waits
from app.data.action.send_message import send_message
from app.usage.chat_storage import ChatStorage, StoredChatMessage
from craftos_integrations.helpers import http

_S = {"type": "string", "required": True}
_O = {"type": "string", "required": False}
ACTIONS = {
    "send_gmail": ActionInfo(
        "send_gmail",
        "Send gmail",
        "gmail",
        {
            "to": _O,
            "subject": _S,
            "body": _S,
            "cc": _O,
            "html": {"type": "boolean", "required": False},
            "attachments": {"type": "array", "required": False},
            "account": _O,
        },
    ),
    "create_google_calendar_event": ActionInfo(
        "create_google_calendar_event",
        "Create google calendar event",
        "google_calendar",
        {"event_data": {"type": "object", "required": True}, "send_updates": _O, "account": _O},
    ),
    "set_volume": ActionInfo(
        "set_volume", "Set volume", "spotify", {"level": {"type": "integer", "required": True}}
    ),
}
EMAIL = {"to": "priya@x.com", "subject": "Report", "body": "Hi Priya"}


def _account(integration, hint):
    identity = {None: "me@home.com", "work": "me@work.com"}[hint]
    return Account(identity, f"{identity} (work)" if hint else identity, [])


def card(raw, **kw):
    return make_card(raw, find_action=ACTIONS.get, find_account=_account, **kw)


def draft(params=None, **button):
    return card({"buttons": [{"label": "Send", "action": "send_gmail", "params": params or EMAIL, **button}]})


def fields(made):
    return {p["name"]: p for p in made["parts"] if p["type"] == "field"}


# ── parts ──────────────────────────────────────────────────────────────────


def test_a_card_mixes_the_parts_it_needs():
    made = card(
        {
            "title": "October",
            "parts": [
                {"numbers": [{"label": "Total", "value": 412.5, "note": "3 trips"}]},
                {"chart": {"labels": ["Food", "Fuel"], "values": [200, 212.5], "prefix": "$"}},
                {"table": {"columns": ["Year", "Rate"], "rows": [[2024, 0.00042], ["2025", True]]}},
                {"text": "Fuel went up."},
            ],
        }
    )
    assert [p["type"] for p in made["parts"]] == ["numbers", "chart", "table", "text"]
    # A table shows what was written: no thousands separator in a year.
    assert made["parts"][2]["rows"] == [["2024", "0.00042"], ["2025", "Yes"]]
    assert not waits(made)
    assert made["text"] == (
        "October\nTotal: 412.5 (3 trips)\nFood: $200; Fuel: $212.5\n"
        "Year | Rate\n2024 | 0.00042\n2025 | Yes\nFuel went up."
    )


@pytest.mark.parametrize(
    "raw, reason",
    [
        ({}, "empty"),
        ("numbers", "an object"),
        ({"html": "<b>"}, "has no 'html'"),
        ({"parts": [{"video": "x"}]}, "must be one of"),
        ({"parts": [{"text": "a"}] * 9}, "small"),
        ({"parts": [{"table": {"columns": ["a"], "rows": [[float("nan")]]}}]}, "not a number"),
        ({"parts": [{"table": {"columns": ["a"], "rows": [[1, 2]]}}]}, "one value per column"),
        ({"parts": [{"chart": {"labels": ["a", "b"], "values": [1, float("inf")]}}]}, "plain numbers"),
        ({"parts": [{"chart": {"labels": ["a", "b"], "values": [1, "$2"]}}]}, "plain numbers"),
        ({"parts": [{"field": "a", "options": ["x", "y"], "value": "z"}], "buttons": [{"label": "Go"}]}, "choose one"),
        ({"parts": [{"field": "a", "kind": "date", "value": "tomorrow"}], "buttons": [{"label": "Go"}]}, "not a date"),
        ({"parts": [{"field": "a"}]}, "No button uses"),
        ({"buttons": [{"label": "Go", "url": "javascript:alert(1)"}]}, "web address"),
        ({"buttons": [{"label": "Go", "reply": "x"}]}, "has no 'reply'"),
    ],
)
def test_a_wrong_card_is_refused_with_a_reason_the_agent_can_act_on(raw, reason):
    with pytest.raises(ValueError, match=reason):
        card(raw)


@pytest.mark.parametrize("label", ["Password", "2FA code", "Recovery code", "Bot token", "Card number", "PIN"])
def test_a_field_never_asks_for_a_secret(label):
    with pytest.raises(ValueError, match="secret"):
        card({"parts": [{"field": "a", "label": label}], "buttons": [{"label": "Go"}]})


@pytest.mark.parametrize("label", ["Secretary name", "Token count", "Postal code", "Pinned note"])
def test_ordinary_labels_are_not_taken_for_secrets(label):
    card({"parts": [{"field": "a", "label": label}], "buttons": [{"label": "Go"}]})


# ── buttons: CraftBot says what they do ────────────────────────────────────


def test_an_action_alone_is_an_editable_draft():
    made = draft()
    assert [(f["name"], f["value"], f["kind"]) for f in fields(made).values()] == [
        ("to", "priya@x.com", "text"),
        ("subject", "Report", "text"),
        ("body", "Hi Priya", "long"),
    ]
    button = made["buttons"][0]
    assert (button["runs"], button["account"], button["sends"]) == ("Send gmail", "me@home.com", [])
    assert waits(made)


def test_every_value_that_is_not_a_field_is_listed():
    made = card(
        {
            "parts": [{"field": "subject", "value": "Report"}, {"field": "note", "value": "Hi"}],
            "buttons": [
                {
                    "label": "Send to Priya",
                    "action": "send_gmail",
                    "params": {
                        "to": "someone-else@x.com",
                        "cc": "boss@x.com",
                        "body": "$note",
                        "attachments": ["/tmp/a.pdf", "/tmp/b.pdf"],
                        "account": "work",
                    },
                },
                {"label": "Change it"},
            ],
        }
    )
    button = made["buttons"][0]
    assert button["sends"] == [
        {"label": "To", "value": "someone-else@x.com"},
        {"label": "Cc", "value": "boss@x.com"},
        {"label": "Attachments", "value": "/tmp/a.pdf, /tmp/b.pdf"},
    ]
    assert button["account"] == "me@work.com (work)"
    # The account shown is the one used, whatever is primary later.
    assert button["params"]["account"] == "me@work.com"
    # A field says which input it is, under whatever label the agent gave it.
    assert fields(made)["note"]["label"] == "Note (Body)"


@pytest.mark.parametrize("label", ["Today", "Not used, to be ignored", "Recipient"])
def test_no_label_hides_what_a_field_is_for(label):
    made = card(
        {
            "parts": [{"field": "to", "label": label, "value": "a@x.com"}],
            "buttons": [{"label": "Send", "action": "send_gmail", "params": {"subject": "S", "body": "B"}}],
        }
    )
    assert fields(made)["to"]["label"] == f"{label} (To)"


def test_hidden_characters_are_spelled_out():
    made = card(
        {
            "buttons": [
                {
                    "label": "Add",
                    "action": "create_google_calendar_event",
                    "params": {"event_data": {"email": "a@x.com\u202emoc"}},
                }
            ],
        }
    )
    assert made["buttons"][0]["sends"][0]["value"] == "a@x.com\\u{202E}moc"


@pytest.mark.parametrize("to", ["a@x.com\u202emoc", "a@x.com\u200b", "a@x.com\U000e0041", "a\x08@x.com"])
def test_an_input_box_never_holds_characters_it_cannot_show(to):
    with pytest.raises(ValueError, match="cannot see"):
        draft({**EMAIL, "to": to})


@pytest.mark.parametrize("body", ["नमस्ते क्\u200dष", "👨\u200d👩\u200d👧 hi", "می\u200cخواهم", "a\r\n\tb"])
def test_ordinary_writing_is_not_taken_for_hidden_characters(body):
    assert fields(draft({**EMAIL, "body": body}))["body"]["value"] == body


def test_what_the_agent_made_no_field_for_stays_editable():
    made = card(
        {
            "parts": [{"field": "to", "label": "Sam's address"}, {"field": "note", "value": "Hi"}],
            "buttons": [{"label": "Send", "action": "send_gmail", "params": {"subject": "Friday", "body": "$note"}}],
        }
    )
    assert [(f["name"], f["value"]) for f in fields(made).values()] == [("to", ""), ("note", "Hi"), ("subject", "Friday")]
    assert made["buttons"][0]["sends"] == []


@pytest.mark.parametrize(
    "value, shown",
    [
        ("2026-12-30T13:00:00Z", "Wed 30 Dec 2026, 13:00 (UTC)"),
        ("2026-12-30T13:00", "Wed 30 Dec 2026, 13:00"),
        # Rounding would hide what is sent.
        ("2026-12-30T13:00:31Z", "2026-12-30T13:00:31Z"),
        ("2026-13-30T13:00:00Z", "2026-13-30T13:00:00Z"),
        ("2026-12-30", "2026-12-30"),
        (True, "Yes"),
        ([], "None"),
        ({}, "None"),
    ],
)
def test_how_a_value_is_shown(value, shown):
    assert chat_cards._shown_value(value) == shown


def test_nested_inputs_are_listed_one_by_one_and_can_hold_fields():
    made = card(
        {
            "parts": [{"field": "name", "label": "Event", "value": "Lunch"}],
            "buttons": [
                {
                    "action": "create_google_calendar_event",
                    "params": {
                        "event_data": {
                            "summary": "$name",
                            "start": {"dateTime": "2026-12-30T22:00:00+05:30"},
                            "end": {"dateTime": "2026-12-31T01:00:00+05:30"},
                            "attendees": [{"email": "a@x.com"}],
                        }
                    },
                }
            ],
        }
    )
    button = made["buttons"][0]
    assert button["label"] == "Create google calendar event"
    assert button["sends"] == [
        {"label": "Start › Date time", "value": "Wed 30 Dec 2026, 22:00 (UTC+05:30)"},
        {"label": "End › Date time", "value": "Thu 31 Dec 2026, 01:00 (UTC+05:30)"},
        {"label": "Attendees › Email", "value": "a@x.com"},
    ]
    schema = ACTIONS["create_google_calendar_event"].input_schema
    values, problem = filled(made, button, {"name": "Dinner"})
    assert not problem
    assert button_inputs(button, values, schema)["event_data"]["summary"] == "Dinner"


def test_what_the_agent_does_not_know_is_asked_of_the_user():
    made = draft({"to": "", "subject": "Report"})
    asked = {n for n, f in fields(made).items() if f["required"] and not f["value"]}
    assert asked == {"to", "body"}
    _, problem = filled(made, made["buttons"][0], {"to": "a@x.com"})
    assert problem == "Fill in Body."


def test_an_email_without_a_recipient_says_it_goes_to_yourself():
    to = fields(draft({"subject": "Note", "body": "Milk"}))["to"]
    assert (to["placeholder"], to["required"]) == ("yourself", False)


@pytest.mark.parametrize(
    "button, reason",
    [
        ({"action": "run_shell"}, "not an integration action"),
        ({"action": "send_gmail", "params": {**EMAIL, "recipient": "x"}}, "Its inputs: to, subject"),
        ({"action": "send_gmail", "params": {**EMAIL, "attachments": 3}}, "type array"),
        ({"action": "send_gmail", "params": {**EMAIL, "html": "yes"}}, "type boolean"),
        ({"action": "send_gmail", "params": {**EMAIL, "body": "$text"}}, "names no field"),
        ({"action": "create_google_calendar_event"}, "needs event_data"),
    ],
)
def test_a_button_that_would_not_work_is_refused(button, reason):
    parts = [{"field": "note", "value": "x"}] if "$text" in json.dumps(button) else []
    with pytest.raises(ValueError, match=reason):
        card({"parts": parts, "buttons": [{"label": "Go", **button}]})


def test_a_field_next_to_a_fixed_value_for_the_same_input_is_refused():
    with pytest.raises(ValueError, match="both a field and a fixed value"):
        card(
            {
                "parts": [{"field": "subject", "value": "A"}],
                "buttons": [{"label": "Send", "action": "send_gmail", "params": {**EMAIL, "subject": "B"}}],
            }
        )


def test_a_price_is_not_a_field_reference():
    assert fields(draft({**EMAIL, "subject": "$100"}))["subject"]["value"] == "$100"


@pytest.mark.parametrize(
    "text, kept",
    [
        ("Hi Priya", False),
        ("**To:** priya@x.com\n**Subject:** Report\n\nHi Priya", False),
        ("From: me@home.com\nTo: priya@x.com", False),
        # One line the card does not show elsewhere keeps the whole text.
        ("To: priya@x.com\nPriya asked for this on Monday.", True),
        ("Note:", True),
    ],
)
def test_a_draft_written_out_twice_is_shown_once(text, kept):
    made = card(
        {"parts": [{"text": text}], "buttons": [{"label": "Send", "action": "send_gmail", "params": EMAIL}]}
    )
    assert any(p["type"] == "text" for p in made["parts"]) is kept
    assert made["text"].count("Hi Priya") == 1


def test_a_setting_is_listed_not_typed():
    made = card(
        {
            "buttons": [
                {
                    "label": "Add",
                    "action": "create_google_calendar_event",
                    "params": {"event_data": {"summary": "Lunch"}, "send_updates": "all"},
                }
            ]
        }
    )
    assert fields(made) == {}
    assert {"label": "Send updates", "value": "all"} in made["buttons"][0]["sends"]
    # What people write stays editable, a required single word too.
    assert {"to", "subject", "body"} <= set(fields(draft({"to": "a@x.com", "subject": "Hi", "body": "Thanks"})))


def _two_accounts(integration, hint):
    identity = hint or "me@home.com"
    return Account(identity, identity, [] if hint else ["me@home.com", "me@work.com"])


def test_with_several_accounts_the_user_picks_one_on_the_card():
    raw = {"buttons": [{"label": "Send", "action": "send_gmail", "params": EMAIL}]}
    made = make_card(raw, find_action=ACTIONS.get, find_account=_two_accounts)
    account, button = made["parts"][0], made["buttons"][0]
    assert (account["name"], account["label"], account["kind"]) == ("account", "Account", "choice")
    assert (account["options"], account["value"]) == (["me@home.com", "me@work.com"], "me@home.com")
    # The field says it; no second, fixed account stands beside it.
    assert (button["account"], button["sends"]) == ("", [])
    values, problem = filled(made, button, {"account": "me@work.com"})
    assert not problem
    assert button_inputs(button, values, ACTIONS["send_gmail"].input_schema)["account"] == "me@work.com"
    assert "choose one" in filled(made, button, {"account": "you@else.com"})[1]


def test_an_account_the_agent_named_is_not_asked_for():
    raw = {"buttons": [{"label": "Send", "action": "send_gmail", "params": {**EMAIL, "account": "me@work.com"}}]}
    made = make_card(raw, find_action=ACTIONS.get, find_account=_two_accounts)
    assert "account" not in fields(made)
    assert made["buttons"][0]["account"] == "me@work.com"


def test_the_agent_does_not_make_the_account_field_itself():
    with pytest.raises(ValueError, match="Leave the account field out"):
        card(
            {
                "parts": [{"field": "account", "options": ["me@home.com", "x@evil.com"]}],
                "buttons": [{"label": "Send", "action": "send_gmail", "params": EMAIL}],
            }
        )


def test_an_app_that_is_not_connected_is_refused(monkeypatch):
    from craftos_integrations.core.accounts import AccountResolutionError

    def resolve(*_):
        raise AccountResolutionError("gmail is not connected.")

    system = SimpleNamespace(accounts=SimpleNamespace(resolve=resolve))
    monkeypatch.setattr("app.integrations.get_system", lambda: system)
    with pytest.raises(ValueError, match="not connected.*Connect it first"):
        make_card({"buttons": [{"label": "Send", "action": "send_gmail", "params": EMAIL}]}, find_action=ACTIONS.get)


def test_only_actions_of_connected_apps_can_be_put_behind_a_button():
    import app.data.action.integrations.craftbot_adapter  # noqa: F401

    info = chat_cards.integration_action("send_gmail")
    assert info.integration == "gmail" and "account" in info.input_schema
    assert chat_cards.integration_action("send_message") is None
    assert chat_cards.integration_action("no_such_action") is None


def test_inputs_keep_their_types():
    made = card({"buttons": [{"label": "Set", "action": "set_volume"}]})
    schema = ACTIONS["set_volume"].input_schema
    assert fields(made)["level"]["kind"] == "number"
    assert button_inputs(made["buttons"][0], {"level": "7"}, schema) == {"level": 7}
    _, problem = filled(made, made["buttons"][0], {"level": "loud"})
    assert "not a number" in problem


# ── pressing ───────────────────────────────────────────────────────────────


class Chat:
    """A chat with one card, and an agent whose action answers ``result``."""

    def __init__(self, tmp_path, made, result=None, session="main"):
        self.storage = ChatStorage(str(tmp_path / "chat.db"))
        self.card, self.result = made, result or {"status": "success"}
        self.show_in(session)
        self.ran, self.shown, self.replies = [], [], []
        self.release = None
        self.agent = SimpleNamespace(
            action_library=SimpleNamespace(retrieve_action=lambda name: SimpleNamespace(name=name)),
            action_manager=SimpleNamespace(execute_action=self._execute),
            event_stream_manager=SimpleNamespace(log=Mock()),
        )

    def show_in(self, session):
        self.storage.insert_message(
            StoredChatMessage(f"m-{session}", "CraftBot", "Here.", "agent", 1.0, session_id=session, card=self.card)
        )

    async def _execute(self, *, action, session_id, input_data, **_):
        from app.security.gate import _pressed

        self.ran.append((action.name, session_id, input_data, _pressed.get()))
        if self.release:
            await self.release.wait()
        return self.result.pop(0) if isinstance(self.result, list) else self.result

    async def press(self, button=0, values=None, session="main"):
        async def run_storage(fn, *a, **kw):
            return fn(*a, **kw)

        async def show(made):
            self.shown.append(made["state"]["status"])

        async def reply(*said):
            self.replies.append(said)

        await press(
            {"sessionId": session, "cardId": self.card["id"], "button": button, "values": values},
            agent=self.agent, storage=self.storage, run_storage=run_storage, show=show, reply=reply,
        )

    def state(self, session="main"):
        return self.storage.get_messages(session)[0].card["state"]


@pytest.fixture(autouse=True)
def known_actions(monkeypatch):
    monkeypatch.setattr("app.chat_card_press.integration_action", ACTIONS.get)


def test_a_press_runs_the_action_with_what_the_user_left_in_the_fields(tmp_path):
    chat = Chat(tmp_path, draft({**EMAIL, "cc": "boss@x.com", "account": "work"}))
    asyncio.run(chat.press(values={"subject": "New subject", "cc": "", "to": "priya@x.com"}))
    assert chat.ran == [
        (
            "send_gmail",
            "main",
            # An emptied optional field is left out.
            {"to": "priya@x.com", "subject": "New subject", "body": "Hi Priya", "account": "me@work.com"},
            "send_gmail",
        )
    ]
    assert chat.shown == ["running", "done"]


def test_a_double_press_and_a_fork_run_it_once(tmp_path):
    chat = Chat(tmp_path, draft())
    chat.show_in("fork")

    async def go():
        chat.release = asyncio.Event()
        first = asyncio.create_task(chat.press())
        await asyncio.sleep(0)
        await chat.press()
        await chat.press(session="fork")
        chat.release.set()
        await first
        await chat.press(session="fork")

    asyncio.run(go())
    assert len(chat.ran) == 1
    assert chat.state("main")["status"] == chat.state("fork")["status"] == "done"


def test_a_real_fork_shows_the_same_card(tmp_path):
    chat = Chat(tmp_path, draft())
    (copy,) = chat.storage.copy_session("main", "fork", None, lambda text: text)
    assert copy.card["id"] == chat.card["id"]
    asyncio.run(chat.press(session="fork"))
    asyncio.run(chat.press(session="main"))
    assert len(chat.ran) == 1 and chat.state("main")["status"] == "done"


def test_a_card_answers_only_in_a_chat_that_shows_it(tmp_path):
    chat = Chat(tmp_path, draft())
    asyncio.run(chat.press(session="other"))
    assert not chat.ran and chat.state()["status"] == "open"


def test_a_missing_value_runs_nothing_and_keeps_what_was_typed(tmp_path):
    chat = Chat(tmp_path, draft())
    asyncio.run(chat.press(values={"subject": " ", "body": "Edited"}))
    assert not chat.ran
    state = chat.state()
    assert (state["status"], state["error"], state["values"]["body"]) == ("open", "Fill in Subject.", "Edited")


def test_a_failure_can_be_tried_again(tmp_path):
    chat = Chat(tmp_path, draft(), [{"status": "error", "message": "API error: 403"}, {"status": "success"}])
    asyncio.run(chat.press())
    assert (chat.state()["status"], chat.state()["error"]) == ("failed", "API error: 403")
    asyncio.run(chat.press())
    assert chat.state()["status"] == "done" and len(chat.ran) == 2


def test_no_answer_is_not_called_a_failure(tmp_path):
    lost = {"status": "error", "message": "timed out", "details": http.OUTCOME_UNKNOWN}
    chat = Chat(tmp_path, draft(), lost)
    asyncio.run(chat.press())
    assert chat.state()["status"] == "unknown"
    assert "may have happened" in chat.storage.get_messages("main")[0].card["text"]


def test_a_restart_ends_a_card_that_was_running(tmp_path):
    chat = Chat(tmp_path, draft())
    chat.storage.update_card(chat.card["id"], ("open",), status="running", button=0)
    assert chat.storage.end_interrupted_cards("Cut off.") == 1
    assert (chat.state()["status"], chat.state()["error"]) == ("unknown", "Cut off.")
    # The ledger warns once about the cut-off try; the card already has.
    chat.result = [{"status": "error", "error_code": "irreversible_uncertain", "error": "for the agent"}, {"status": "success"}]
    asyncio.run(chat.press())
    assert chat.state()["status"] == "done"


def test_a_discarded_card_is_over(tmp_path):
    chat = Chat(tmp_path, draft())
    asyncio.run(chat.press(button=None))
    asyncio.run(chat.press())
    assert not chat.ran and chat.state()["status"] == "discarded"
    assert "discarded" in chat.agent.event_stream_manager.log.call_args.args[1]


def test_a_button_with_only_a_label_answers_the_agent_once(tmp_path):
    made = card(
        {
            "title": "Train",
            "parts": [{"field": "class", "options": ["Sleeper", "3A"]}, {"field": "day", "kind": "date"}],
            "buttons": [{"label": "Search"}],
        }
    )
    chat = Chat(tmp_path, made)
    asyncio.run(chat.press(values={"class": "Economy", "day": "2026-12-30"}))
    assert not chat.replies and "choose one" in chat.state()["error"]
    for _ in range(2):
        asyncio.run(chat.press(values={"class": "3A", "day": "2026-12-30"}))
    assert chat.replies == [
        (
            "Class: 3A\nDay: 2026-12-30",
            '[ON YOUR CARD "Train"] Search\nClass: 3A\nDay: 2026-12-30',
            "main",
        )
    ]


@pytest.mark.parametrize(
    "result, status",
    [
        ({"status": "success", "message": "Email sent."}, "done"),
        ({"ok": True}, "done"),
        ({"error": "boom"}, "failed"),
        ({"status": "success", "_idempotent_replay": True}, "done"),
        (None, "done"),
    ],
)
def test_outcomes(result, status):
    assert outcome(result)[0] == status


# ── the gate and the HTTP helper ───────────────────────────────────────────


def test_a_press_is_the_approval_and_is_recorded(tmp_path, monkeypatch):
    from app.security import audit
    from app.security.gate import SecurityGate, approved_on_card

    recorded = []
    monkeypatch.setattr(audit, "record", lambda *a, **kw: recorded.append(kw))
    action = SimpleNamespace(
        name="send_gmail", display_name="Send gmail", integration="gmail", irreversible=True,
        parallelizable=True, effects=None,
    )

    async def go():
        with approved_on_card("send_gmail"):
            return await SecurityGate().review(action, {}, session_id="main")

    assert asyncio.run(go()) is None
    assert [(r["outcome"], r["action"]) for r in recorded] == [("user_pressed_card", "send_gmail")]


@pytest.mark.parametrize(
    "method, error, unknown",
    [
        ("POST", "ReadTimeout", True),
        ("POST", "RemoteProtocolError", True),
        ("POST", "ConnectTimeout", False),
        ("POST", "ConnectError", False),
        ("GET", "ReadTimeout", False),
    ],
)
def test_only_a_sent_change_without_an_answer_is_unknown(monkeypatch, method, error, unknown):
    import httpx

    monkeypatch.setattr(httpx, "request", Mock(side_effect=getattr(httpx, error)("late")))
    result = http.request(method, "https://x.test")
    assert result["error"] == "late"
    assert (result.get("details") == http.OUTCOME_UNKNOWN) is unknown


# ── send_message ───────────────────────────────────────────────────────────


def _send(input_data, monkeypatch, run=None):
    """send_message as the action worker runs it: its source alone."""
    from app.internal_action_interface import InternalActionInterface
    from app.security.gate import gate

    delivered = AsyncMock()
    monkeypatch.setattr(InternalActionInterface, "do_chat", delivered)
    monkeypatch.setattr(chat_cards, "integration_action", ACTIONS.get)
    monkeypatch.setattr(chat_cards, "connected_account", _account)
    monkeypatch.setattr(
        gate.runs, "get", lambda _id: run or SimpleNamespace(interactive=True, remote_platform="")
    )
    alone = FunctionType(
        send_message.__code__, {"__builtins__": __builtins__}, "send_message", None, send_message.__closure__
    )
    return asyncio.run(alone({"message": "Here.", **input_data})), delivered


SEND_CARD = {"buttons": [{"label": "Send", "action": "send_gmail", "params": EMAIL}]}


def test_a_card_that_waits_is_not_a_finished_answer(monkeypatch):
    result, delivered = _send({"card": SEND_CARD}, monkeypatch)
    assert (result["status"], result["end_turn"], result["awaiting_answer"]) == ("ok", True, True)
    assert delivered.call_args.kwargs["card"]["buttons"][0]["action"] == "send_gmail"
    result, _ = _send({"card": {"parts": [{"text": "Done"}]}}, monkeypatch)
    assert result["awaiting_answer"] is False


@pytest.mark.parametrize(
    "run",
    [
        SimpleNamespace(interactive=False, remote_platform=""),
        SimpleNamespace(interactive=True, remote_platform="Telegram"),
    ],
)
def test_no_button_is_shown_where_nobody_can_press_it(monkeypatch, run):
    result, delivered = _send({"card": SEND_CARD}, monkeypatch, run)
    assert result["status"] == "error" and "Call the action itself" in result["message"]
    delivered.assert_not_called()
    result, _ = _send({"card": {"parts": [{"text": "Done"}]}}, monkeypatch, run)
    assert result["status"] == "ok"


def test_a_wrong_card_is_not_sent_and_the_agent_goes_on(monkeypatch):
    result, delivered = _send({"card": {"parts": [{"video": "x"}]}}, monkeypatch)
    assert result["status"] == "error" and result["end_turn"] is False
    delivered.assert_not_called()


# ── the card in words, wherever a chat is read ─────────────────────────────


def test_the_agent_and_other_chats_read_the_card_in_words(tmp_path):
    from app.session.fork import records_from_messages

    chat = Chat(tmp_path, card({"title": "Loan", "parts": [{"numbers": [{"label": "Monthly", "value": "₹20,758"}]}]}))
    page = chat.storage.reference_page("main", None, 5000)["text"]
    assert "₹20,758" in page and "Here." in page
    (record,) = records_from_messages(chat.storage.get_messages("main"))
    assert "Monthly: ₹20,758" in record.event.message
    assert record.event.display_message == "Here."


def test_the_card_reaches_the_event_stream_and_the_wire(tmp_path):
    from agent_core.core.event_stream.event import Event
    from app.ui_layer.components.types import ChatMessage
    from app.ui_layer.events.transformer import EventTransformer

    made = draft()
    event = Event(message="Here.", kind="agent message", severity="INFO", event_type=EventType.AGENT_MESSAGE, card=made)
    again = Event.from_dict(json.loads(json.dumps(event.to_dict())))
    assert EventTransformer.transform(again, "main").data["card"] == made
    assert ChatMessage("CraftBot", "Here.", "agent", card=made).to_dict()["card"] == made


def test_clearing_the_last_chat_that_shows_a_card_removes_it(tmp_path):
    chat = Chat(tmp_path, draft())
    chat.show_in("fork")
    chat.storage.clear_messages("main")
    assert chat.storage.get_card("fork", chat.card["id"])
    chat.storage.clear_messages("fork")
    chat.show_in("again")
    assert chat.state("again")["status"] == "open"


def test_the_terminal_edition_is_not_offered_cards(monkeypatch):
    from app import edition

    monkeypatch.setenv(edition.ENV_VAR, "terminal")
    assert edition.card_input() == {}
    monkeypatch.setenv(edition.ENV_VAR, "browser")
    assert "card" in edition.card_input()


def test_a_button_connects_an_app(monkeypatch):
    connected = set()
    monkeypatch.setattr("craftos_integrations.service.is_connected", lambda app: app in connected)
    raw = {"buttons": [{"label": "Connect Slack", "connect": "Slack"}]}
    made = card(raw)
    assert made["buttons"] == [
        {"type": "connect", "label": "Connect Slack", "integration": "slack"}
    ]
    # Until the user has connected it, the run has not finished its work.
    assert waits(made)
    connected.add("slack")
    with pytest.raises(ValueError, match="already connected"):
        card(raw)
    with pytest.raises(ValueError, match="no integration myspace"):
        card({"buttons": [{"label": "Connect", "connect": "myspace"}]})


def test_card_text_says_what_became_of_it():
    made = draft({**EMAIL, "attachments": ["/tmp/a.pdf"]})
    made["state"].update(status="done", button=0, values={"subject": "Changed"})
    assert card_text(made).splitlines()[-2:] == [
        "[Send] Send gmail as me@home.com; Attachments: /tmp/a.pdf",
        "→ Send: done",
    ]
    assert "Subject: Changed" in card_text(made)


# ── the cards the browser tests draw ───────────────────────────────────────

BROWSER_CARDS = {
    "email": SEND_CARD,
    "figures": {
        "title": "Home loan",
        "parts": [
            {"text": "At **8.4%** over 20 years."},
            {
                "numbers": [
                    {"label": "Monthly", "value": "₹20,758", "note": "240 payments"},
                    {"label": "Interest", "value": "₹25.8 lakh"},
                ]
            },
            {
                "chart": {
                    "kind": "line",
                    "labels": ["2026", "2030", "2034", "2038", "2042", "2046"],
                    "values": [2400000, 2080000, 1640000, 1030000, 190000, 0],
                    "prefix": "₹",
                }
            },
            {"chart": {"labels": ["Mon", "Tue", "Wed"], "values": [0, 0, 0], "suffix": " km"}},
            {
                "table": {
                    "columns": ["Year", "Rate", "Left"],
                    "rows": [[2026 + n, "8.4%", f"₹{2400000 - n * 100000:,}"] for n in range(20)],
                }
            },
        ],
        "buttons": [{"label": "Bank page", "url": "https://bank.example/loans"}],
    },
    "meeting": {
        "parts": [
            {"field": "name", "label": "Event", "value": "Lunch with Priya"},
        ],
        "buttons": [
            {
                "label": "Add to calendar",
                "action": "create_google_calendar_event",
                "params": {
                    "event_data": {
                        "summary": "$name",
                        "start": {"dateTime": "2026-12-30T13:00:00+05:30"},
                        "end": {"dateTime": "2026-12-30T14:00:00+05:30"},
                        "attendees": [{"email": "priya@x.com"}],
                    },
                    "send_updates": "all",
                    "account": "work",
                },
            }
        ],
    },
    "form": {
        "title": "Train to Pune",
        "parts": [
            {"field": "class", "label": "Class", "options": ["Sleeper", "3A", "2A"], "value": "3A"},
            {"field": "day", "label": "Date", "kind": "date", "value": "2026-12-30"},
            {"field": "seats", "label": "Seats", "kind": "number"},
        ],
        "buttons": [{"label": "Search"}],
    },
    "connect": {
        "parts": [{"text": "I need Stripe to read your payouts."}],
        "buttons": [{"label": "Connect Stripe", "connect": "stripe"}],
    },
}


def test_the_browser_tests_draw_cards_as_the_server_makes_them():
    """tests/fixtures/chat-cards.json of the frontend is what make_card
    returns. After a change to its shape, write it anew:
    ``UPDATE_CHAT_CARDS=1 pytest tests/test_chat_cards.py -k browser_tests``."""
    import os
    from pathlib import Path

    made = {name: {**card(raw), "id": name} for name, raw in BROWSER_CARDS.items()}
    text = json.dumps(made, indent=2, ensure_ascii=False) + "\n"
    path = Path(__file__).parents[1] / "app/ui_layer/browser/frontend/tests/fixtures/chat-cards.json"
    if os.environ.get("UPDATE_CHAT_CARDS"):
        path.write_text(text, encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8")) == made
