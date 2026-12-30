"""The security gate: approvals by declared effect, taint, and fallbacks."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.security import audit
from app.security.approvals import ApprovalBroker, Decision
from app.security.content import RunRegistry
from app.security.gate import SecurityGate, effects_of, result_source_of
from app.security.policy import (
    ContentSource,
    Effect,
    SecurityLevel,
    SecurityStore,
    set_store_for_tests,
)
from app.triggers.sources import TriggerSource


def _action(name="act", **kw):
    defaults = dict(
        effects=None,
        result_source=None,
        integration=None,
        irreversible=False,
        parallelizable=True,
    )
    defaults.update(kw)
    return SimpleNamespace(name=name, display_name=name.title(), **defaults)


@pytest.fixture
def store(tmp_path):
    s = SecurityStore(tmp_path / "security.json")
    set_store_for_tests(s)
    audit.set_log_for_tests(audit.AuditLog(tmp_path / "audit.jsonl"))
    yield s
    set_store_for_tests(None)
    audit.set_log_for_tests(None)


def _gate(answer=None):
    """A gate whose UI answers every card with ``answer`` (None: no UI)."""
    approvals = ApprovalBroker()
    runs = RunRegistry()
    asked = []
    if answer is not None:

        async def notify(message):
            if message["type"] == "security_approval_request":
                asked.append(message["data"])
                asyncio.get_running_loop().call_soon(
                    approvals.resolve, message["data"]["id"], answer
                )

        approvals.attach_ui(notify, lambda session_id: True)
    return SecurityGate(approvals, runs), runs, asked


def _owner_run(runs, session="s1"):
    runs.turn_started(
        session,
        source=TriggerSource.USER_MESSAGE.value,
        origin={"platform": "CraftBot Interface"},
        starts_run=True,
    )


# ── declared effects ──


def test_effects_follow_declarations_not_names():
    assert effects_of(_action(effects=[])) == frozenset()
    assert effects_of(_action(effects=["execute"])) == {Effect.EXECUTE}
    assert effects_of(_action(effects=["something_new"])) == {Effect.EXECUTE}
    # Undeclared code can do anything.
    assert effects_of(_action()) == {Effect.EXECUTE}
    # Integration actions: writes are marked irreversible or non-parallelizable.
    assert effects_of(_action(integration="github")) == frozenset()
    assert effects_of(_action(integration="github", parallelizable=False)) == {
        Effect.SEND_EXTERNAL
    }
    assert result_source_of(_action(integration="github")) == ContentSource.NETWORK
    assert result_source_of(_action()) == ContentSource.LOCAL


# ── Auto mode on: nothing changes ──


def test_auto_mode_on_never_asks(store):
    gate, runs, asked = _gate(Decision.DENY)
    _owner_run(runs)
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out is None and asked == []


def test_strict_turns_auto_mode_off(store):
    store.set_level(SecurityLevel.ENHANCED)
    assert store.policy.auto_mode
    store.set_level(SecurityLevel.STRICT)
    assert not store.policy.auto_mode and store.policy.gate_active
    assert not store.policy.customized
    store.update({"auto_mode": True})  # turned back on: Strict, customized
    assert store.policy.auto_mode and store.policy.customized
    store.set_level(SecurityLevel.ENHANCED)  # the level decides again
    assert store.policy.auto_mode and not store.policy.customized


def test_strict_asks_before_a_high_risk_action(store):
    store.set_level(SecurityLevel.STRICT)
    gate, runs, asked = _gate(Decision.DENY)
    _owner_run(runs)
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out["error_code"] == "approval_denied" and len(asked) == 1


# ── Auto mode off ──


def test_high_risk_action_asks_and_runs_when_allowed(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_ONCE)
    _owner_run(runs)
    out = asyncio.run(
        gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1")
    )
    assert out is None
    assert asked[0]["action_name"] == "run_shell" and asked[0]["reason"] == "high_risk"


def test_denied_action_is_not_run_and_denials_add_up(store):
    store.update({"auto_mode": False})
    gate, runs, _ = _gate(Decision.DENY)
    _owner_run(runs)
    act = _action("run_shell", effects=["execute"])
    for _ in range(3):
        out = asyncio.run(gate.review(act, {}, session_id="s1"))
    assert out["error_code"] == "approval_denied"
    assert "3 actions in a row" in out["error"]


def test_session_grant_covers_the_rest_of_the_session(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_SESSION)
    _owner_run(runs)
    act = _action("run_shell", effects=["execute"])
    asyncio.run(gate.review(act, {}, session_id="s1"))
    asyncio.run(gate.review(act, {}, session_id="s1"))
    assert len(asked) == 1


def test_low_risk_action_does_not_ask(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.DENY)
    _owner_run(runs)
    out = asyncio.run(gate.review(_action(effects=["write_files"]), {}, session_id="s1"))
    assert out is None and asked == []


def test_untrusted_content_makes_any_effect_ask(store):
    store.set_level(SecurityLevel.ENHANCED)
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_ONCE)
    _owner_run(runs)
    gate.after(_action("web_fetch", effects=[], result_source="network"), "{}", session_id="s1")
    asyncio.run(gate.review(_action(effects=["write_files"]), {}, session_id="s1"))
    assert asked and asked[0]["reason"] == "untrusted_content"


def test_unattended_run_with_nobody_to_ask_is_refused(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(None)
    runs.turn_started(
        "s1", source=TriggerSource.CRON_JOB.value, origin={}, starts_run=True
    )
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out["error_code"] == "approval_unavailable" and asked == []
    assert "started by a cron job" in out["error"]
    assert "Nothing is waiting" in out["error"] and "waiting for them" not in out["error"]


def test_unattended_run_asks_in_the_open_window(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_ONCE)
    runs.turn_started(
        "s1", source=TriggerSource.SCHEDULED.value, origin={}, starts_run=True
    )
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out is None and len(asked) == 1


def test_owner_on_a_chat_app_is_refused_with_a_reason(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_ONCE)
    runs.turn_started(
        "s1",
        source=TriggerSource.USER_MESSAGE.value,
        origin={"platform": "Telegram", "owner_authenticated": True},
        starts_run=True,
    )
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out["error_code"] == "approval_unavailable" and "Telegram" in out["error"]


# ── the owner writing from a chat app ──

TELEGRAM = {
    "platform": "Telegram",
    "integration_type": "telegram_bot",
    "account": "bot1",
    "channel_id": "555",
    "contact_id": "555",
    "is_self_message": True,
    "owner_authenticated": True,
}


def _phone_run(runs, origin=TELEGRAM):
    runs.turn_started(
        "s1", source=TriggerSource.USER_MESSAGE.value, origin=dict(origin), starts_run=True
    )


def _text_to(integration="telegram_bot", param="chat_id"):
    return _action(
        "send_text", integration=integration, irreversible=True, recipient_param=param
    )


def test_a_text_reply_to_the_owners_chat_needs_no_approval(store):
    store.set_level(SecurityLevel.STRICT)
    gate, runs, asked = _gate(Decision.DENY)
    _phone_run(runs)
    runs.mark_tainted("s1", "a web page")  # even after reading outside content

    def review(action, inputs):
        return asyncio.run(gate.review(action, inputs, session_id="s1"))

    assert review(_text_to(), {"chat_id": "555", "text": "hi"}) is None
    assert review(_text_to(), {"chat_id": "555", "account": "bot1", "text": "hi"}) is None
    # Anyone else, another account, another platform or a file still asks
    # (here nobody can answer, so they are refused).
    for action, inputs in [
        (_text_to(), {"chat_id": "999", "text": "hi"}),
        (_text_to(), {"chat_id": "555", "account": "bot2", "text": "hi"}),
        (_text_to("discord", "channel_id"), {"channel_id": "555", "content": "hi"}),
        (_action("send_photo", integration="telegram_bot", irreversible=True), {"chat_id": "555"}),
    ]:
        assert review(action, inputs)["error_code"] == "approval_unavailable"
    assert asked == []


def test_sending_a_text_does_not_mark_the_run_as_reading_outside_content():
    from app.data.action.integrations.telegram import telegram_actions  # noqa: F401
    from agent_core.core.action_framework.registry import registry_instance

    gate, runs, _ = _gate(None)
    _phone_run(runs)
    declared = registry_instance.find_action_by_name("send_telegram_bot_message")
    send = _action(
        "send_telegram_bot_message",
        integration=declared["integration"],
        result_source=declared["result_source"],
        irreversible=True,
    )
    gate.after(send, '{"status": "success"}', session_id="s1")
    assert not runs.get("s1").tainted


def test_the_owners_own_chat_can_be_named_me(store):
    store.update({"auto_mode": False})
    gate, runs, _ = _gate(Decision.DENY)
    _phone_run(runs, {
        "platform": "WhatsApp",
        "integration_type": "whatsapp_web",
        "channel_id": "6012@c.us",
        "contact_id": "6012@c.us",
        "is_self_message": True,
    })
    send = _text_to("whatsapp_web", "to")
    assert asyncio.run(gate.review(send, {"to": "user", "message": "hi"}, session_id="s1")) is None
    out = asyncio.run(gate.review(send, {"to": "6099", "message": "hi"}, session_id="s1"))
    assert out["error_code"] == "approval_unavailable"


def test_a_group_chat_is_not_the_owners_chat(store):
    store.set_level(SecurityLevel.STRICT)
    gate, approvals, asked = _chat_gate()
    _phone_run(gate.runs)  # earlier, a private Telegram chat
    gate.runs.turn_started(
        "s1",
        source=TriggerSource.USER_MESSAGE.value,
        origin={**TELEGRAM, "integration_type": "discord", "channel_id": "guild-chan", "group_chat": True},
        starts_run=True,
    )
    assert gate.runs.get("s1").owner_chat is None

    async def run():
        task = asyncio.create_task(
            gate.review(_text_to("discord", "channel_id"), {"channel_id": "guild-chan", "content": "hi"}, session_id="s1")
        )
        while not asked:
            await asyncio.sleep(0)
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "3")
        return await task

    # The reply to the group asks, and it is asked in the private chat.
    assert asyncio.run(run())["error_code"] == "approval_denied"
    assert asked[0][0].channel_id == "555"


def test_a_third_partys_run_has_no_owner_chat():
    runs = RunRegistry()
    _phone_run(runs, {**TELEGRAM, "is_self_message": False, "owner_authenticated": False})
    assert runs.get("s1").owner_chat is None


def _chat_gate(delivered=True, told=None, yielding=False):
    """A gate that asks in the owner's chat and records what it asked (and,
    with ``told``, what it said afterwards). ``yielding``: sending a prompt
    or an outcome gives up control, as a real chat app does on the network."""
    approvals = ApprovalBroker()
    asked = []

    async def ask(chat, request):
        asked.append((chat, request))
        if yielding:
            await asyncio.sleep(0)
        return delivered

    async def tell(chat, outcome):
        if told is not None:
            told.append(outcome)
        if yielding:
            await asyncio.sleep(0)

    approvals.attach_chat(ask, tell)
    return SecurityGate(approvals, RunRegistry()), approvals, asked


def _answered(gate, approvals, asked, answers):
    """Review a command while the owner's chat sends ``answers``."""

    async def run():
        task = asyncio.create_task(
            gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1")
        )
        while not asked:
            await asyncio.sleep(0)
        taken = [await approvals.answer_from_chat(*answer) for answer in answers]
        return await task, taken

    return asyncio.run(run())


def test_an_approval_is_asked_and_answered_in_the_owners_chat(store):
    store.set_level(SecurityLevel.STRICT)
    gate, approvals, asked = _chat_gate()
    _phone_run(gate.runs)
    out, taken = _answered(gate, approvals, asked, [
        ("telegram_bot", "bot1", "999", "2"),  # another chat
        ("telegram_bot", "bot1", "555", "yes"),  # not 1, 2 or 3: a normal message
        ("telegram_bot", "bot1", "555", "2"),
    ])
    assert out is None and taken == [False, False, True]
    chat, request = asked[0]
    assert chat.channel_id == "555" and request.action_name == "run_shell"
    # "2" allowed it for the session: the same command no longer asks.
    again = asyncio.run(gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1"))
    assert again is None and len(asked) == 1


def test_a_deny_from_the_chat_refuses_the_action(store):
    store.set_level(SecurityLevel.STRICT)
    gate, approvals, asked = _chat_gate()
    _phone_run(gate.runs)
    out, taken = _answered(gate, approvals, asked, [("telegram_bot", "", "555", "３")])
    assert taken == [True] and out["error_code"] == "approval_denied"


def test_a_background_run_asks_in_the_chat_the_owner_last_wrote_from(store):
    store.set_level(SecurityLevel.STRICT)
    gate, approvals, asked = _chat_gate()
    _phone_run(gate.runs)
    gate.runs.turn_started("c1", source=TriggerSource.CRON_JOB.value, origin={}, starts_run=True)

    async def run():
        task = asyncio.create_task(
            gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="c1")
        )
        while not asked:
            await asyncio.sleep(0)
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "1")
        return await task

    assert asyncio.run(run()) is None
    assert asked[0][0].channel_id == "555"


def test_one_approval_at_a_time_in_a_chat_and_late_answers_are_told(store):
    store.set_level(SecurityLevel.STRICT)
    told = []
    gate, approvals, asked = _chat_gate(told=told)
    _phone_run(gate.runs)

    async def run():
        first = asyncio.create_task(
            gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1")
        )
        second = asyncio.create_task(
            gate.review(_action("run_shell", effects=["execute"]), {"command": "pwd"}, session_id="s1")
        )
        while len(approvals.pending()) < 2:
            await asyncio.sleep(0)
        assert len(asked) == 1  # the second waits its turn
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "1")
        assert await first is None
        while len(asked) < 2:
            await asyncio.sleep(0)
        assert asked[1][1].inputs == {"command": "pwd"}
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "3")
        assert (await second)["error_code"] == "approval_denied"
        # A third answer comes too late: the chat is told, the agent never sees it.
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "2")

    asyncio.run(run())
    assert told == ["allow_once", "deny", "ended"]


def test_requests_opened_at_once_in_a_chat_are_asked_one_at_a_time(store):
    """Two requests opened together (two cron runs at 09:00, a parent and its
    sub-agent) must not both be asked: the owner's answer to the first would
    settle the second, and the first would time out."""
    store.set_level(SecurityLevel.STRICT)
    told = []
    gate, approvals, asked = _chat_gate(told=told, yielding=True)
    _phone_run(gate.runs)

    def review(command):
        return asyncio.create_task(
            gate.review(_action("run_shell", effects=["execute"]), {"command": command}, session_id="s1")
        )

    async def settle():
        for _ in range(10):
            await asyncio.sleep(0)

    async def run():
        first, second = review("ls"), review("pwd")
        await settle()
        assert [r.inputs for _, r in asked] == [{"command": "ls"}]
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "1")
        assert await first is None
        third = review("whoami")  # opens while the first's outcome is sent
        await settle()
        assert [r.inputs for _, r in asked] == [{"command": "ls"}, {"command": "pwd"}]
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "3")
        assert (await second)["error_code"] == "approval_denied"
        await settle()
        assert asked[2][1].inputs == {"command": "whoami"}
        assert await approvals.answer_from_chat("telegram_bot", "bot1", "555", "1")
        assert await third is None

    asyncio.run(run())
    assert told == ["allow_once", "deny", "allow_once"]


def test_an_approval_that_cannot_be_sent_is_refused_at_once(store):
    store.set_level(SecurityLevel.STRICT)
    gate, approvals, asked = _chat_gate(delivered=False)
    _phone_run(gate.runs)
    out = asyncio.run(gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1"))
    assert out["error_code"] == "approval_unavailable" and "could not be sent" in out["error"]
    assert "Nothing is waiting" in out["error"] and approvals.pending() == []


def test_memory_upkeep_saves_its_files_at_strict(store):
    store.set_level(SecurityLevel.STRICT)
    gate, runs, asked = _gate(None)
    runs.turn_started("m", source=TriggerSource.MEMORY.value, origin={}, starts_run=True)

    def review(action):
        return asyncio.run(gate.review(action, {}, session_id="m"))

    assert review(_action("stream_edit", effects=["write_files"])) is None
    assert review(_action("run_shell", effects=["execute"]))["error_code"] == "approval_unavailable"


def test_no_window_open_is_refused(store):
    store.update({"auto_mode": False})
    gate, runs, _ = _gate(None)
    _owner_run(runs)
    out = asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    assert out["error_code"] == "approval_unavailable"


def test_third_party_message_taints_the_run_and_owner_run_clears_it():
    runs = RunRegistry()
    runs.turn_started(
        "s1",
        source=TriggerSource.USER_MESSAGE.value,
        origin={"platform": "Discord"},
        starts_run=True,
    )
    assert runs.get("s1").tainted
    _owner_run(runs)
    assert not runs.get("s1").tainted


def test_network_results_are_always_marked_as_data(store):
    gate, runs, _ = _gate(None)
    wrapped = gate.after(_action("web_fetch", effects=[], result_source="network"), "page", session_id="s1")
    assert "UNTRUSTED_CONTENT" in wrapped and "page" in wrapped
    assert gate.after(_action("read_file", effects=[]), "text", session_id="s1") == "text"


def test_decisions_are_audited_with_an_intact_chain(store):
    store.set_level(SecurityLevel.ENHANCED)
    store.update({"auto_mode": False})
    gate, runs, _ = _gate(Decision.DENY)
    _owner_run(runs)
    asyncio.run(gate.review(_action(effects=["execute"]), {}, session_id="s1"))
    log = audit.get_log()
    ok, count, broken = log.verify()
    assert ok and count == 1 and broken is None
    assert log.entries()[0]["outcome"] == "user_deny"


def test_a_sub_agents_approvals_show_and_are_granted_in_its_chat(store):
    store.update({"auto_mode": False})
    gate, runs, asked = _gate(Decision.ALLOW_SESSION)
    _owner_run(runs, "chat-1")
    runs.link_child("sub_1", "chat-1")
    act = _action("write_thing", effects=["send_external"])
    assert asyncio.run(gate.review(act, {}, session_id="sub_1")) is None
    assert asked[0]["session_id"] == "chat-1"
    # The grant covers the chat and every sub-agent it starts.
    runs.link_child("sub_2", "chat-1")
    assert asyncio.run(gate.review(act, {}, session_id="sub_2")) is None
    assert asyncio.run(gate.review(act, {}, session_id="chat-1")) is None
    assert len(asked) == 1


@pytest.mark.parametrize("auto_mode", [False, True])
def test_an_approval_names_the_row_of_its_action(store, monkeypatch, auto_mode):
    """In the chat itself; the action of a sub-agent has no row there."""
    from agent_core.core.impl.action.context import current_action_run_id
    from app.security import command_review

    async def undecided(*args, **kwargs):
        return "ask", "no model"

    monkeypatch.setattr(command_review, "review_with_model", undecided)
    store.update({"auto_mode": auto_mode, "check_commands": True})
    gate, runs, asked = _gate(Decision.ALLOW_ONCE)
    _owner_run(runs, "chat-1")
    runs.link_child("sub_1", "chat-1")
    act = _action("run_shell", effects=["execute"])

    async def review(session_id):
        current_action_run_id.set(f"row of {session_id}")
        await gate.review(act, {"command": "rm -rf build"}, session_id=session_id)

    for session_id in ("chat-1", "sub_1"):
        asyncio.run(review(session_id))
    assert [request["run_id"] for request in asked] == ["row of chat-1", None]


def test_allowing_a_file_change_for_the_session_covers_every_file_change(store):
    store.set_level(SecurityLevel.STRICT)
    gate, runs, asked = _gate(Decision.ALLOW_SESSION)
    _owner_run(runs)
    write = _action("write_file", effects=["write_files"])
    edit = _action("stream_edit", effects=["write_files"])
    assert asyncio.run(gate.review(write, {"file_path": "a.md"}, session_id="s1")) is None
    assert asked[0]["grant_scope"] == "files"
    assert asyncio.run(gate.review(edit, {"file_path": "b.md"}, session_id="s1")) is None
    # A command still asks on its own.
    asyncio.run(gate.review(_action("run_shell", effects=["execute"]), {"command": "ls"}, session_id="s1"))
    assert len(asked) == 2 and asked[1]["grant_scope"] == "command"


def test_a_sub_agent_shares_its_parents_run():
    runs = RunRegistry()
    runs.turn_started(
        "parent", source=TriggerSource.CRON_JOB.value, origin={}, starts_run=True
    )
    runs.link_child("sub_1", "parent")
    assert not runs.get("sub_1").interactive
    runs.mark_tainted("sub_1", "a web page")
    assert runs.get("parent").tainted


def test_clearing_a_chat_forgets_its_approvals_and_run(store, monkeypatch):
    from app.security import gate as gate_module

    store.update({"auto_mode": False})
    g, runs, asked = _gate(Decision.ALLOW_SESSION)
    monkeypatch.setattr(gate_module, "gate", g)
    _owner_run(runs, "chat-1")
    runs.mark_tainted("chat-1", "a web page")
    act = _action("send_thing", effects=["send_external"])
    asyncio.run(g.review(act, {}, session_id="chat-1"))
    assert g.approvals.is_granted("chat-1", "send_thing")
    gate_module.forget_session("chat-1")
    assert not g.approvals.is_granted("chat-1", "send_thing")
    assert not runs.get("chat-1").tainted
