"""CraftBot's known secrets never reach the app's log files.

The app logs through ``app.logger``, whose sinks write ``all.log`` and each
session's ``session.log``. These tests log through it, so they catch a masking
patcher that is never installed, a traceback that bypasses the masking, and a
sink that prints a traceback's local variables (``diagnose``).
"""

from __future__ import annotations

import importlib

import pytest

from app import logger as app_logger

# The module itself (agent_core.utils exports the loguru logger under its name).
core_logger = importlib.import_module("agent_core.utils.logger")

SECRET = "sk-test-SECRET-0123456789abcdef"
LOCAL_VALUE = "LOCAL-VARIABLE-VALUE"


@pytest.fixture
def run_logs():
    """A fresh app log run (in the disposable test home) with a redactor
    that hides SECRET, as app/security/redact.py installs at startup."""
    previous = core_logger._redactor
    core_logger.set_redactor(lambda message: message.replace(SECRET, "[REDACTED]"))
    app_logger.define_log_level()
    yield app_logger._run_log_dir
    core_logger.set_redactor(previous)


def _log_texts(run_dir):
    app_logger.logger.complete()
    return [
        (run_dir / "all.log").read_text(encoding="utf-8"),
        (run_dir / "main" / "session.log").read_text(encoding="utf-8"),
    ]


def _fail_with_local():
    token = LOCAL_VALUE
    raise ValueError(f"provider rejected {SECRET}", len(token) * 0)


def test_known_secrets_are_masked_in_messages_and_tracebacks(run_logs):
    app_logger.logger.info(f"calling the provider with {SECRET}")
    try:
        _fail_with_local()
    except ValueError:
        app_logger.logger.exception("provider call failed")

    for text in _log_texts(run_logs):
        assert SECRET not in text
        assert text.count("[REDACTED]") >= 2  # the message and the exception
        assert "ValueError" in text and "_fail_with_local" in text  # traceback kept
        assert LOCAL_VALUE not in text


def test_tracebacks_never_print_local_variables(run_logs):
    core_logger.set_redactor(None)  # loguru renders the traceback itself
    try:
        _fail_with_local()
    except ValueError:
        app_logger.logger.exception("provider call failed")

    for text in _log_texts(run_logs):
        assert "_fail_with_local" in text
        assert LOCAL_VALUE not in text
