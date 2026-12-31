# -*- coding: utf-8 -*-
"""The idle fold: main is folded while nobody waits (app/idle_fold.py).

Main's history used to be folded only when the next request would not fit
the model's window. Now it is also folded once it has been idle for
context.idle_fold_minutes and the events a fold would collapse are at least
context.idle_fold_percent of the input budget. These tests pin:

* both conditions are needed, and an active session is never folded;
* one decision per idle stretch: no fold follows a fold (or a failed one)
  before the session's next model call;
* the share counts only what a fold removes, so it drops to nothing after a
  fold whatever the window;
* the summary is the standalone call, not a request on the session history;
* the two settings and their off switch.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import app.idle_fold as idle_fold
from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.event_stream.event_stream import (
    EventStream,
    get_cached_token_count as idle_tokens,
)
from agent_core.core.impl.llm import LLMCallType
from agent_core.core.impl.llm.interface import LLMInterface, RequestUsage
from app import config as app_config

HOUR = 3600.0


class _Main:
    """A main session as the idle fold sees it."""

    def __init__(self, *, last=0.0, now=2 * HOUR, share=0.5, active=False):
        self.last, self.now, self.share, self.active = last, now, share, active
        self.folds = 0
        self.fails = False

    async def fold(self):
        self.folds += 1
        if self.fails:
            raise RuntimeError("summary call failed")
        self.share = 0.0
        return 1000

    def watcher(self):
        return idle_fold.IdleFold(
            is_active=lambda: self.active,
            last_request_at=lambda: self.last,
            foldable_share=lambda: self.share,
            fold=self.fold,
            now=lambda: self.now,
        )


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(idle_fold, "get_idle_fold_minutes", lambda: 60)
    monkeypatch.setattr(idle_fold, "get_idle_fold_percent", lambda: 40)


def _check(watcher):
    return asyncio.run(watcher.check())


# ── when it folds ────────────────────────────────────────────────────────────


def test_an_idle_main_holding_enough_is_folded():
    main = _Main()
    assert _check(main.watcher()) is True
    assert main.folds == 1


@pytest.mark.parametrize(
    "state",
    [
        {"now": 59 * 60.0},  # not idle long enough
        {"share": 0.39},  # not enough to fold
        {"active": True},  # a turn is running or queued, or a fold is
        {"last": None},  # no model call yet
    ],
)
def test_it_needs_every_condition(state):
    main = _Main(**state)
    assert _check(main.watcher()) is False
    assert main.folds == 0


def test_the_threshold_itself_folds():
    main = _Main(now=HOUR, share=0.40)
    assert _check(main.watcher()) is True


@pytest.mark.parametrize("getter", ["get_idle_fold_minutes", "get_idle_fold_percent"])
def test_zero_turns_it_off(monkeypatch, getter):
    monkeypatch.setattr(idle_fold, getter, lambda: 0)
    main = _Main()
    assert _check(main.watcher()) is False
    assert main.folds == 0


# ── once per idle stretch ────────────────────────────────────────────────────


def test_no_fold_follows_a_fold_in_the_same_stretch():
    main = _Main()
    watcher = main.watcher()
    assert _check(watcher) is True
    main.share = 0.9  # even if the share were still met
    main.now += 10 * HOUR
    assert _check(watcher) is False
    assert main.folds == 1


def test_a_stretch_below_the_threshold_is_decided_once():
    main = _Main(share=0.1)
    watcher = main.watcher()
    shares = []
    watcher._foldable_share = lambda: shares.append(1) or main.share
    for _ in range(5):
        assert _check(watcher) is False
    assert shares == [1]  # measured once, not every minute


def test_the_next_model_call_starts_a_new_stretch():
    main = _Main()
    watcher = main.watcher()
    assert _check(watcher) is True
    # Main ran again, grew again and went idle again.
    main.last, main.now, main.share = 5 * HOUR, 7 * HOUR, 0.6
    assert _check(watcher) is True
    assert main.folds == 2


def test_a_failed_fold_is_not_retried_before_the_next_model_call():
    main = _Main()
    main.fails = True
    watcher = main.watcher()
    with pytest.raises(RuntimeError):
        _check(watcher)
    assert _check(watcher) is False
    assert main.folds == 1


def test_the_loop_survives_an_invalid_setting(monkeypatch):
    """Invalid when CraftBot starts, corrected later: main is folded then,
    without a restart."""
    monkeypatch.setattr(idle_fold, "CHECK_INTERVAL_SECONDS", 0.01)
    minutes = {"value": None}

    def read():
        if minutes["value"] is None:
            raise app_config.ConfigurationError("idle_fold_minutes is invalid")
        return minutes["value"]

    monkeypatch.setattr(idle_fold, "get_idle_fold_minutes", read)
    main = _Main()

    async def run():
        task = asyncio.create_task(main.watcher().run())
        await asyncio.sleep(0.05)
        assert not task.done() and main.folds == 0
        minutes["value"] = 60
        for _ in range(200):
            if main.folds:
                break
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(run())
    assert main.folds == 1


def test_the_loop_survives_a_failed_fold(monkeypatch):
    main = _Main()
    main.fails = True
    watcher = main.watcher()
    monkeypatch.setattr(idle_fold, "CHECK_INTERVAL_SECONDS", 0)

    async def run():
        task = asyncio.create_task(watcher.run())
        for _ in range(20):
            await asyncio.sleep(0)
        assert not task.done()
        task.cancel()

    asyncio.run(run())
    assert main.folds == 1


# ── what counts toward the share ─────────────────────────────────────────────


class _StandaloneLLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def __init__(self):
        self.calls = 0

    def generate_response(self, user_prompt=None, prompt_name=None, **kw):
        self.calls += 1
        return "STANDALONE SUMMARY"


def _stream(llm, events=400):
    es = EventStream(llm=llm, temp_dir=None)
    for i in range(events):
        es.log("action_end", f"action {i} produced output " + "x " * 50)
    es.mark_delivered()
    return es


def test_only_events_older_than_the_kept_tail_are_foldable():
    es = _stream(_StandaloneLLM())
    everything = es.foldable_tokens(keep_tokens=0)
    assert 0 < es.foldable_tokens(keep_tokens=5000) < everything
    assert es.foldable_tokens(keep_tokens=10**9) == 0


def test_next_to_nothing_is_foldable_right_after_a_fold():
    es = _stream(_StandaloneLLM())
    before = es.foldable_tokens(keep_tokens=5000)
    assert es.summarize_by_LLM(keep_tokens=5000, prune=False) > 0
    # The fold's own notice joins the tail, so an event or two slips past it.
    assert es.foldable_tokens(keep_tokens=5000) < before / 50


class _SessionLLM:
    def __init__(self, budget):
        self.budget = budget
        self.side_requests = []

    def input_budget(self):
        return self.budget

    def generate_side_response_with_session(self, *args, **kwargs):
        self.side_requests.append(args)
        return '{"summary": "SUMMARY ON HISTORY"}'


# A session of the tests' own: no other test has state registered for it.
SESSION = "idle-fold-test"


def _router(monkeypatch, es, budget):
    monkeypatch.setattr(app_config, "get_keep_recent_tokens", lambda: 5000)
    monkeypatch.setattr(
        router_module,
        "get_event_stream_manager",
        lambda: SimpleNamespace(
            has_stream=lambda sid: sid == SESSION, get_stream_by_id=lambda sid: es
        ),
    )
    llm = _SessionLLM(budget)
    router = router_module.ActionRouter(
        None, llm, SimpleNamespace(make_prompt=lambda **kw: ("BASE", ""))
    )
    return router, llm


def test_the_share_is_of_the_input_budget_and_ends_with_the_fold(monkeypatch):
    standalone = _StandaloneLLM()
    es = _stream(standalone)
    router, llm = _router(monkeypatch, es, budget=50_000)
    foldable = es.foldable_tokens(keep_tokens=5000)

    assert router.foldable_share(SESSION) == pytest.approx(foldable / 50_000)
    assert router.foldable_share("another") == 0.0

    assert asyncio.run(router.fold_session(SESSION, on_history=False)) > 0
    assert router.foldable_share(SESSION) < 0.01


def test_a_small_window_does_not_keep_the_share_met(monkeypatch):
    # The fixed part of a request can exceed any percent of a small window;
    # the share ignores it, so a folded stream reads as nothing to fold.
    es = _stream(_StandaloneLLM())
    router, _ = _router(monkeypatch, es, budget=8_000)
    assert router.foldable_share(SESSION) > 0.4
    asyncio.run(router.fold_session(SESSION, on_history=False))
    assert router.foldable_share(SESSION) < 0.05


def test_the_idle_fold_summary_is_the_standalone_call(monkeypatch):
    standalone = _StandaloneLLM()
    es = _stream(standalone)
    router, llm = _router(monkeypatch, es, budget=50_000)
    asyncio.run(router.fold_session(SESSION, on_history=False))
    assert llm.side_requests == [] and standalone.calls == 1
    assert es.head_summary == "STANDALONE SUMMARY"


def test_events_the_model_has_not_received_are_never_foldable():
    # Logged while main was idle (a notice, a third party's message): the
    # model has not read them, so they neither count nor fold.
    es = _stream(_StandaloneLLM(), events=50)
    for i in range(400):
        es.log("action_end", f"late event {i} " + "x " * 50)
    # Everything delivered is old enough now, and nothing else counts.
    delivered = sum(
        idle_tokens(r) for r in es.tail_events if "late event" not in r.compact_line()
    )
    assert es.foldable_tokens(keep_tokens=0) == delivered
    es.summarize_by_LLM(keep_tokens=0, prune=False)
    assert sum("late event" in r.compact_line() for r in es.tail_events) == 400


def test_a_summary_that_fails_leaves_the_stream_as_it_was(monkeypatch):
    class _Failing(_StandaloneLLM):
        def generate_response(self, **kw):
            raise RuntimeError("request too large for this model")

    es = _stream(_Failing())
    router, _ = _router(monkeypatch, es, budget=50_000)
    before = (es.head_summary, len(es.tail_events), es.foldable_tokens(5000))
    with pytest.raises(RuntimeError):
        asyncio.run(router.fold_session(SESSION, on_history=False))
    assert (es.head_summary, len(es.tail_events), es.foldable_tokens(5000)) == before


def test_end_to_end_idle_stretches(monkeypatch):
    """The watcher on a real stream and router: fold, hold, fold again only
    after main ran and grew again."""
    standalone = _StandaloneLLM()
    es = _stream(standalone)
    router, _ = _router(monkeypatch, es, budget=50_000)
    clock = {"last": 0.0, "now": 2 * HOUR}
    folds = []

    async def fold():
        freed = await router.fold_session(SESSION, on_history=False)
        folds.append(freed)
        return freed

    watcher = idle_fold.IdleFold(
        is_active=lambda: False,
        last_request_at=lambda: clock["last"],
        foldable_share=lambda: router.foldable_share(SESSION),
        fold=fold,
        now=lambda: clock["now"],
    )

    assert _check(watcher) is True and standalone.calls == 1
    # Hours later, still the same stretch: nothing more happens.
    for hours in (3, 10, 48):
        clock["now"] = hours * HOUR
        assert _check(watcher) is False
    assert standalone.calls == 1

    # Main runs again but adds little: idle again, below the threshold.
    es.log("action_end", "a short turn")
    es.mark_delivered()
    clock.update(last=50 * HOUR, now=52 * HOUR)
    assert _check(watcher) is False and standalone.calls == 1

    # It grows back past the threshold and goes idle: folded again.
    for i in range(400):
        es.log("action_end", f"more work {i} " + "x " * 50)
    es.mark_delivered()
    clock.update(last=60 * HOUR, now=61 * HOUR)
    assert _check(watcher) is True and standalone.calls == 2
    assert len(folds) == 2 and all(folds)


def test_the_agent_folds_main_only_and_standalone():
    import inspect

    from app import agent_base

    src = inspect.getsource(agent_base.AgentBase.__init__)
    wiring = src[src.index("self._idle_fold = IdleFold(") :]
    wiring = wiring[: wiring.index("self._idle_fold_task")]
    assert "self.fold_session(MAIN_SESSION_ID, on_history=False)" in wiring
    assert wiring.count("MAIN_SESSION_ID") == 5 and "session_id" not in wiring


# ── the session's last model call ────────────────────────────────────────────


def test_the_last_request_is_the_latest_of_any_call_type():
    llm = LLMInterface.__new__(LLMInterface)
    llm._last_requests = {}
    assert llm.last_request_at("main") is None

    def usage(at):
        return RequestUsage(
            input_tokens=1, cached_tokens=0, started_at=at, surface="s", model="m"
        )

    llm._last_requests = {
        f"main:{LLMCallType.ACTION_SELECTION}": usage(100.0),
        "main:other": usage(250.0),
        "mainly:other": usage(900.0),  # another session
    }
    assert llm.last_request_at("main") == 250.0


# ── configuration ────────────────────────────────────────────────────────────


def test_shipped_defaults():
    with patch.object(app_config, "get_settings", return_value={"context": {}}):
        assert app_config.get_idle_fold_minutes() == 60
        assert app_config.get_idle_fold_percent() == 40


def test_zero_is_a_valid_setting():
    settings = {"context": {"idle_fold_minutes": 0, "idle_fold_percent": 0}}
    with patch.object(app_config, "get_settings", return_value=settings):
        assert app_config.get_idle_fold_minutes() == 0
        assert app_config.get_idle_fold_percent() == 0


@pytest.mark.parametrize(
    "key, value",
    [
        ("idle_fold_minutes", -1),
        ("idle_fold_minutes", True),
        ("idle_fold_minutes", "60"),
        ("idle_fold_minutes", 1.5),
        ("idle_fold_percent", -1),
        ("idle_fold_percent", 101),
        ("idle_fold_percent", "40"),
    ],
)
def test_an_invalid_setting_is_a_configuration_error(key, value):
    with patch.object(
        app_config, "get_settings", return_value={"context": {key: value}}
    ):
        with pytest.raises(app_config.ConfigurationError):
            getattr(app_config, f"get_{key}")()
