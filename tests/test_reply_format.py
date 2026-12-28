# -*- coding: utf-8 -*-
"""How replies render is stated once, per edition (prompt audit T11).

send_message's ``message`` parameter once said "terminal friendly format and
DO NOT include mark down" in every interface, while the browser chat (and the
terminal edition on the same socket) renders agent messages as Markdown, so
replies came out flat where formatting would have shown. The parameter now
carries the rule of the edition this process serves (``edition.reply_format``),
which is fixed per process, so the action list stays cache-stable. These
tests pin:

* the browser edition says replies render as Markdown;
* the terminal edition, whose client renders Markdown too, says the same and
  keeps tables narrow;
* the parameter carries the process's own edition rule;
* the role text no longer carries interface sections.
"""

from __future__ import annotations

import pytest

from app import edition


def _format(edition_name, monkeypatch) -> str:
    monkeypatch.setenv(edition.ENV_VAR, edition_name)
    return edition.reply_format()


def test_browser_edition_says_replies_render_as_markdown(monkeypatch):
    text = _format("browser", monkeypatch)
    assert text.startswith("The chat renders it") and "as Markdown" in text
    assert "100 characters" not in text


def test_terminal_edition_says_replies_render_as_markdown(monkeypatch):
    text = _format("terminal", monkeypatch)
    assert "The terminal renders it" in text and "as Markdown" in text
    assert "100 characters" in text and "never send HTML" in text


@pytest.mark.parametrize("edition_name", ["browser", "terminal"])
def test_the_reply_format_is_the_same_on_every_call(edition_name, monkeypatch):
    # Part of the action list: it must not vary between calls.
    assert _format(edition_name, monkeypatch) == _format(edition_name, monkeypatch)


def test_the_message_parameter_carries_the_edition_rule():
    import app.data.action.send_message  # noqa: F401  (registers the action)
    from agent_core.core.action_framework.registry import registry_instance

    found = registry_instance.find_action_by_name("send_message")
    description = found["input_schema"]["message"]["description"]
    assert edition.reply_format() in description
    assert "Replies section" not in description


def test_the_role_text_has_no_interface_sections():
    from app.agent_base import AgentBase

    agent = AgentBase.__new__(AgentBase)
    role = agent._generate_role_info_prompt()
    assert role == "You are a general computer-use AI agent."
