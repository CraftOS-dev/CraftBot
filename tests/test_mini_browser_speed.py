"""Mini Browser speed settings and operation timing.

* Human-like input is off by default (opt-in), and one fleet-wide switch
  turns it on for every session's browser.
* The wait after an action follows the core's settle / data-wait settings
  (defaults when a core has none), clamped like every other setting.
* Every operation's time is split into phases and reported once, never as
  part of the result the model reads.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.mini_browser import config, ops, timing
from app.mini_browser.config import MiniBrowserSettings, clean_setting
from app.mini_browser.fleet import BrowserFleet


def test_humanlike_input_is_off_by_default():
    assert MiniBrowserSettings().humanlike is False
    assert ops.humanlike_enabled(None) is False
    assert ops.humanlike_enabled(
        SimpleNamespace(settings=SimpleNamespace(humanlike=True))
    )


def test_settle_settings_have_defaults_and_are_clamped():
    settings = MiniBrowserSettings()
    assert (
        settings.settle_quiet_ms,
        settings.settle_max_ms,
        settings.data_wait_ms,
    ) == (
        120,
        1500,
        4000,
    )
    assert clean_setting("settle_quiet_ms", 5) == (True, 50)
    assert clean_setting("settle_max_ms", 99999) == (True, 5000)
    assert clean_setting("data_wait_ms", "2500") == (True, 2500)
    assert clean_setting("data_wait_ms", "soon") == (False, None)


def _after_action(core, monkeypatch, *, busy: bool = False):
    calls = []

    async def fake_settle(
        page, *, quiet_ms=ops.SETTLE_QUIET_MS, max_ms=ops.SETTLE_MAX_MS
    ):
        calls.append((quiet_ms, max_ms))
        return False

    monkeypatch.setattr(ops, "settle", fake_settle)

    class Watch:
        pending = False
        commits = 0
        popups: list = []
        waited = []

        @property
        def busy(self):
            return busy and not self.waited

        async def wait_data(self, timeout_s):
            self.waited.append(round(timeout_s, 1))
            return True

    watch = Watch()
    note = asyncio.run(ops.after_action(object(), watch, core=core))
    return note, calls, watch.waited


def test_the_wait_after_an_action_follows_the_core_settings(monkeypatch):
    core = SimpleNamespace(
        settings=SimpleNamespace(
            settle_quiet_ms=90, settle_max_ms=700, data_wait_ms=2000
        )
    )
    note, calls, waited = _after_action(core, monkeypatch, busy=True)
    assert note == ""
    assert calls[0] == (90, 700)
    assert waited and waited[0] <= 2.0


def test_the_wait_after_an_action_has_fast_defaults_without_settings(monkeypatch):
    _, calls, _ = _after_action(None, monkeypatch)
    assert calls == [(ops.AFTER_ACTION_QUIET_MS, ops.AFTER_ACTION_MAX_MS)]
    assert ops.AFTER_ACTION_QUIET_MS < ops.SETTLE_QUIET_MS


def test_one_switch_turns_humanlike_input_on_for_every_browser(monkeypatch):
    saved = []
    monkeypatch.setattr(
        config, "save_setting", lambda key, value: saved.append((key, value))
    )

    class Core:
        def __init__(self):
            self.settings = MiniBrowserSettings()

        def _apply_settings(self, settings):
            self.settings = settings

    fleet = BrowserFleet(settings=MiniBrowserSettings())
    fleet.cores = {"a": Core(), "b": Core()}
    asyncio.run(fleet.set_humanlike(True))
    assert saved == [("humanlike", True)]
    assert all(core.settings.humanlike for core in fleet.cores.values())
    assert fleet._settings.humanlike is True  # browsers started later too


# ── timing ──────────────────────────────────────────────────────────────────


def test_timed_phases_add_up_and_report_once(monkeypatch):
    records = []
    monkeypatch.setattr(timing, "LISTENERS", [records.append])
    timings = {}
    token = timing.OP_TIMINGS.set(timings)
    try:
        with timing.timed("settle"):
            pass
        with timing.timed("settle"):
            pass
        with timing.timed("observe"):
            pass
    finally:
        timing.OP_TIMINGS.reset(token)
    assert set(timings) == {"settle", "observe"}
    result = {
        "status": "success",
        "page": {"url": "https://a.example/", "elements": []},
    }
    record = timing.report(
        "click", "chat", 50.0, {"settle": 20.0, "observe": 10.0}, result
    )
    assert records == [record]
    assert record["act_ms"] == 20.0
    assert record["settle_ms"] == 20.0 and record["observe_ms"] == 10.0
    assert record["page_chars"] > 0 and record["status"] == "success"
    assert "act_ms" not in result and "page_chars" not in result  # never in a result


def test_timed_outside_an_operation_is_a_no_op():
    with timing.timed("settle"):
        pass  # no OP_TIMINGS dict: nothing to add to, nothing raised


def test_a_failing_timing_listener_never_breaks_the_operation(monkeypatch):
    def boom(record):
        raise RuntimeError("listener bug")

    monkeypatch.setattr(timing, "LISTENERS", [boom])
    record = timing.report(
        "read", "chat", 5.0, {}, {"status": "success", "elements": ["[1] link"]}
    )
    assert record["page_chars"] > 0  # a read's observation is the result itself


@pytest.mark.parametrize("result", [None, "text", {"status": "error"}])
def test_timing_report_tolerates_any_result(result):
    record = timing.report("navigate", "chat", 1.0, {}, result)
    assert record["page_chars"] == 0
