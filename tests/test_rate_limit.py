# -*- coding: utf-8 -*-
"""A rate-limited agent waits and carries on (agent_core/.../llm/rate_limit.py).

* the pauses grow to a minute, add up to about ten, then the error stands;
* stopping the turn ends a pause at once, and a pause holds no thread;
* a rate limit is never counted as a failure, so it cannot block other
  sessions through the shared failure latch;
* the SDK clients report a 429 at once instead of sleeping on their thread
  for as long as the provider asks; their other retries stay;
* a decision is asked for again with the very same request;
* a fold that is rate-limited drops nothing.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from agent_core.core.errors import ErrorCategory
from agent_core.core.impl.event_stream.event_stream import EventStream
from agent_core.core.impl.llm import rate_limit
from agent_core.core.impl.llm.errors import LLMErrorInfo, LLMRateLimitedError
from agent_core.core.impl.llm.interface import LLMInterface
from craftos_integrations.llm_oauth import tokens


def limited() -> LLMRateLimitedError:
    info = LLMErrorInfo(
        category=ErrorCategory.RATE_LIMIT,
        title="Rate limited",
        message="Rate limited. Try again shortly.",
        provider="test",
    )
    return LLMRateLimitedError(RuntimeError("429"), info)


@pytest.fixture
def pauses(monkeypatch):
    """The pauses made, none of them really waited for."""
    made = []

    async def sleep(seconds):
        made.append(seconds)

    monkeypatch.setattr(rate_limit, "asyncio", SimpleNamespace(sleep=sleep))
    return made


def answers(*replies):
    """An async call giving ``replies`` in turn (the last one for good)."""
    left = list(replies)

    async def call(*args, **kwargs):
        call.seen.append((args, kwargs))
        reply = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    call.seen = []
    return call


# ── the pauses ───────────────────────────────────────────────────────────────


def test_it_asks_again_after_growing_pauses(pauses):
    call = answers(limited(), limited(), limited(), "reply")
    result = asyncio.run(rate_limit.wait_out_rate_limit(call, 1, key="v"))
    assert result == "reply"
    assert call.seen == [((1,), {"key": "v"})] * 4
    assert [2 <= pauses[0] <= 2.5, 4 <= pauses[1] <= 5, 8 <= pauses[2] <= 10] == [
        True
    ] * 3


def test_after_about_ten_minutes_the_error_stands(pauses):
    call = answers(limited())
    with pytest.raises(LLMRateLimitedError, match="^Rate limited. Try again shortly.$"):
        asyncio.run(rate_limit.wait_out_rate_limit(call))
    assert max(pauses) <= 75
    assert 600 <= sum(pauses) <= 13 * 60


def test_other_errors_are_not_waited_for(pauses):
    call = answers(RuntimeError("bad reply"))
    with pytest.raises(RuntimeError, match="bad reply"):
        asyncio.run(rate_limit.wait_out_rate_limit(call))
    assert pauses == [] and len(call.seen) == 1


def test_stopping_the_turn_ends_a_pause_at_once():
    async def main():
        call = answers(limited())
        turn = asyncio.create_task(rate_limit.wait_out_rate_limit(call))
        await asyncio.sleep(0.05)  # inside the first pause
        turn.cancel()
        started = time.monotonic()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert time.monotonic() - started < 0.5
        assert len(call.seen) == 1

    asyncio.run(main())


# ── the model interface ──────────────────────────────────────────────────────


@pytest.fixture
def provider(monkeypatch):
    """A provider that answers every request with ``provider.status``."""
    # Never the subscription this computer may be signed in to.
    monkeypatch.setattr(tokens, "has_credential", lambda name: False)
    monkeypatch.setattr(tokens, "get_bearer", lambda name: None)
    fake = SimpleNamespace(status=429, requests=0)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            fake.requests += 1
            body = json.dumps({"error": {"message": "slow down"}}).encode()
            self.send_response(fake.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            if fake.status == 429:
                self.send_header("retry-after", "30")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake.url = f"http://127.0.0.1:{server.server_port}"
    yield fake
    server.shutdown()
    server.server_close()


def interface(name: str, url: str) -> LLMInterface:
    llm = LLMInterface(provider=name, api_key="k", model="m")
    (llm.client or llm._anthropic_client).base_url = url
    return llm


@pytest.mark.parametrize("name", ["anthropic", "openai", "deepseek"])
def test_a_rate_limit_is_reported_at_once_and_never_counted(name, provider):
    llm = interface(name, provider.url)
    started = time.monotonic()
    for _ in range(7):  # more than the failure latch allows
        with pytest.raises(LLMRateLimitedError) as error:
            llm.generate_response("system", "user", log_response=False)
    assert time.monotonic() - started < 5  # not the 30s it asks for
    assert provider.requests == 7
    assert llm.consecutive_failures == 0
    assert error.value.last_error_info.category is ErrorCategory.RATE_LIMIT


@pytest.mark.parametrize("name", ["anthropic", "openai"])
def test_the_sdk_still_retries_a_server_error(name, provider):
    provider.status = 500
    llm = interface(name, provider.url)
    with pytest.raises(RuntimeError):
        llm.generate_response("system", "user", log_response=False)
    assert provider.requests == 3
    assert llm.consecutive_failures == 1


def test_a_changed_model_keeps_reporting_at_once(provider):
    llm = interface("openai", provider.url)
    assert llm.reinitialize("openai", api_key="k2")
    llm.client.base_url = provider.url
    with pytest.raises(LLMRateLimitedError):
        llm.generate_response("system", "user", log_response=False)
    assert provider.requests == 1


# ── the fold ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("on_history", [True, False])
def test_a_rate_limited_fold_drops_nothing(on_history):
    replies = [limited(), "SUMMARY"]

    def ask(*args, **kwargs):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    llm = SimpleNamespace(generate_response=ask)
    stream = EventStream(llm=llm, temp_dir=None)
    for i in range(400):
        stream.log("action_end", f"action {i} produced output " + "x " * 50)
    stream.mark_delivered()
    before = list(stream.tail_events)
    summarizer = ask if on_history else None

    with pytest.raises(LLMRateLimitedError):
        stream.summarize_by_LLM(keep_tokens=100, summarizer=summarizer)
    assert stream.tail_events == before and stream.head_summary is None

    assert stream.summarize_by_LLM(keep_tokens=100, summarizer=summarizer) > 0
    assert stream.head_summary == "SUMMARY"
