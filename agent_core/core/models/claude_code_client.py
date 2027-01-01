"""Messages-compatible facade over Claude Code's documented print mode.

CraftBot owns the agent loop. The CLI supplies inference only, with its
tools, MCP servers, hooks and session persistence disabled. Each call sends
the complete conversation as a labelled transcript in one user message;
image blocks remain native image input. Claude Code owns authentication.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from agent_core.core.models.reasoning import reasoning_options
from agent_core.utils.logger import logger
from craftos_integrations.llm_oauth import claude_code

#: The tool the CLI gives the model for ``--json-schema``: the reply is its
#: input, and the CLI checks it against the schema.
STRUCTURED_OUTPUT = "StructuredOutput"

#: Turns a call with a schema may take: a reply that does not match is
#: rejected by the CLI and written again in the next turn.
SCHEMA_MAX_TURNS = 3

_REPLY_AS_TEXT = "Continue this conversation: write your next reply to its final user message in exactly the format the system prompt asks for, not as a message to the user."
#: With a schema the CLI accepts a reply only through StructuredOutput. Asked
#: for JSON text instead, the model wrote text most of the time, and the CLI
#: made it write the same reply again in a second request.
_REPLY_WITH_TOOL = f"Continue this conversation: write your next reply to its final user message by calling the {STRUCTURED_OUTPUT} tool. The tool's input is the JSON object the system prompt asks for. Never write that object as text."


def _content(messages: list[dict], schema=None) -> list[dict]:
    # A single message renders in the same labelled shape as a longer
    # conversation, so each call's blocks are a prefix of the next call's
    # and the CLI's prompt cache carries over from turn 1 to turn 2.
    blocks = [
        {
            "type": "text",
            "text": _REPLY_WITH_TOOL if schema else _REPLY_AS_TEXT,
        }
    ]
    for message in messages:
        blocks.append({"type": "text", "text": f"\n[{message['role']}]\n"})
        content = message.get("content", "")
        if isinstance(content, str):
            blocks.append({"type": "text", "text": content})
            continue
        for block in content:
            if block.get("type") in ("thinking", "redacted_thinking"):
                continue
            if block.get("type") not in ("text", "image"):
                raise ValueError(
                    "Claude Code inference supports text and image messages only."
                )
            blocks.append({k: v for k, v in block.items() if k != "cache_control"})
    return blocks


def _event(line: str):
    """One stream-json output line as a dict, or None."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _text_delta(event: dict) -> str:
    """The reply text a partial-message line carries ("" for any other)."""
    if event.get("type") != "stream_event":
        return ""
    inner = event.get("event") or {}
    if inner.get("type") != "content_block_delta":
        return ""
    delta = inner.get("delta") or {}
    if delta.get("type") != "text_delta":
        return ""
    text = delta.get("text")
    return text if isinstance(text, str) else ""


class _SchemaStream:
    """The reply's text in a call with a schema: the JSON a StructuredOutput
    call's input is written as, read from its partial-message lines. Text
    and thinking outside it are not the reply."""

    def __init__(self) -> None:
        #: StructuredOutput calls begun so far.
        self.attempts = 0
        # The content block of the call being written, in the current message.
        self._block = None

    def read(self, event: dict) -> tuple:
        """(whether a new StructuredOutput call begins, the reply text the
        line carries)."""
        if event.get("type") != "stream_event":
            return False, ""
        inner = event.get("event") or {}
        kind = inner.get("type")
        if kind == "message_start":
            self._block = None
        elif kind == "content_block_start":
            block = inner.get("content_block") or {}
            if (
                block.get("type") == "tool_use"
                and block.get("name") == STRUCTURED_OUTPUT
            ):
                self._block = inner.get("index")
                self.attempts += 1
                return True, ""
        elif kind == "content_block_delta" and inner.get("index") == self._block:
            delta = inner.get("delta") or {}
            if delta.get("type") == "input_json_delta":
                text = delta.get("partial_json")
                return False, text if isinstance(text, str) else ""
        return False, ""


class _Output:
    """What a call's output lines say: its result line, and the
    StructuredOutput calls of the model's messages."""

    def __init__(self) -> None:
        self.final: dict | None = None
        self.attempts: list = []
        #: Each API request's usage, by message id, in order.
        self.requests: dict = {}

    def add(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "result":
            self.final = event
        elif kind == "assistant":
            message = event.get("message") or {}
            if message.get("id") and isinstance(message.get("usage"), dict):
                self.requests[message["id"]] = message["usage"]
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if (
                    block.get("type") == "tool_use"
                    and block.get("name") == STRUCTURED_OUTPUT
                ):
                    self.attempts.append(block.get("input"))

    def structured(self, returncode: int):
        """The object the CLI accepted as matching the schema, or None."""
        final = self.final
        if returncode or final is None or final.get("is_error"):
            return None
        value = final.get("structured_output")
        return value if isinstance(value, dict) else None

    def fallback_text(self):
        """The model's last StructuredOutput input as JSON; None when it made
        no attempt."""
        if not self.attempts:
            return None
        last = self.attempts[-1]
        return last if isinstance(last, str) else json.dumps(last, ensure_ascii=False)


#: Result subtypes meaning the model replied but no reply matched the schema.
SCHEMA_FAILURES = frozenset({"error_max_turns", "error_max_structured_output_retries"})


def _schema_reply(output: _Output, returncode: int):
    """The reply text of a call with a schema: the accepted object as JSON;
    after a schema validation failure, the model's last attempt, so the
    caller's own checks ask for a correction. None for anything else, so the
    call fails as it would without a schema (usage limits, API and auth
    errors must not reach the caller as decision text)."""
    subtype = (output.final or {}).get("subtype", "no result")
    logger.debug(
        f"[CLAUDE CODE] {STRUCTURED_OUTPUT} attempts: {len(output.attempts)} ({subtype})"
    )
    structured = output.structured(returncode)
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False)
    if subtype not in SCHEMA_FAILURES or not output.attempts:
        return None
    text = output.fallback_text()
    if text is not None:
        logger.warning(
            f"[CLAUDE CODE] No reply matched the response schema ({subtype}); "
            "returning the model's own text"
        )
    return text


_INPUT_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def _context_usage(output: _Output, usage: dict) -> dict:
    """``usage`` (the result line's, summed over the call's API requests)
    with the input side of the last request when a reply was written again.

    The input tokens reported for a call are read as its context size (the
    fold decision, LLMInterface._last_input_tokens), and the same figure goes
    to usage reporting; the sum over a retry's requests would count the
    conversation twice. Output tokens stay the total."""
    if len(output.requests) < 2:
        return usage
    last = list(output.requests.values())[-1]
    if not any(last.get(field) for field in _INPUT_FIELDS):
        return usage
    total = sum(usage.get(field) or 0 for field in _INPUT_FIELDS)
    context = sum(last.get(field) or 0 for field in _INPUT_FIELDS)
    logger.debug(
        f"[CLAUDE CODE] {len(output.requests)} requests: reporting the last "
        f"one's {context} input tokens; the retries added {total - context} more"
    )
    return {**usage, **{field: last.get(field) or 0 for field in _INPUT_FIELDS}}


class ClaudeCodeClient:
    def __init__(self, *, timeout: float = 600):
        self.timeout = timeout
        self.messages = self

    def _run_streamed(self, args, stdin_text, directory, env, sink, output, schema):
        """Run the CLI, handing the reply's text to ``sink`` line by line and
        every output line to ``output``.

        With a schema the reply is the StructuredOutput call's input. A call
        the CLI rejected is written again in a new one, which restarts the
        sink (``begin``): its text replaces the rejected one's, as any retry
        inside a call does, so nothing reaches the sink twice.

        Returns the returncode. A watcher ends the process when the caller
        stops the reply (LLMStreamAborted) or the timeout passes.
        """
        import threading
        import time

        from agent_core.core.impl.llm.streaming import LLMStreamAborted, begin, emit

        begin(sink)
        proc = claude_code.open_cli(args, cwd=directory, env_overrides=env)
        stderr_lines: list[str] = []
        timed_out = threading.Event()

        def drain_stderr():
            for line in iter(proc.stderr.readline, ""):
                stderr_lines.append(line)

        def watch():
            deadline = time.monotonic() + self.timeout
            while proc.poll() is None:
                if sink.cancelled or time.monotonic() > deadline:
                    if not sink.cancelled:
                        timed_out.set()
                    proc.kill()
                    return
                time.sleep(0.1)

        reader = threading.Thread(target=drain_stderr, daemon=True)
        watcher = threading.Thread(target=watch, daemon=True)
        reader.start()
        watcher.start()
        reader_state = _SchemaStream() if schema else None
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
            for line in iter(proc.stdout.readline, ""):
                event = _event(line)
                if event is None:
                    continue
                output.add(event)
                if reader_state is None:
                    text = _text_delta(event)
                else:
                    restarted, text = reader_state.read(event)
                    if restarted and reader_state.attempts > 1:
                        begin(sink)
                if text:
                    emit(sink, text)
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            watcher.join(timeout=1)
            reader.join(timeout=1)
        if sink.cancelled:
            raise LLMStreamAborted()
        if timed_out.is_set():
            raise RuntimeError("Claude Code inference timed out.")
        return proc.returncode

    def create(
        self,
        *,
        model: str,
        messages: list[dict],
        system=None,
        max_tokens: int = 16384,
        thinking=None,
        output_config=None,
        extra_body=None,
    ):
        if not claude_code.has_credential():
            raise RuntimeError(
                "Claude subscription disconnected. Reconnect in Settings or save an API key."
            )
        if isinstance(system, list):
            system = "\n\n".join(block.get("text", "") for block in system)
        from agent_core.core.impl.llm.response_schema import current_response_schema

        schema = current_response_schema()
        payload = {
            "type": "user",
            "message": {"role": "user", "content": _content(messages, schema)},
        }
        env = {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_tokens)}
        # The Messages API omits thinking for Off on Claude 4.x; the CLI
        # enables it by default. Use the same model rules as the transport
        # so models whose provider default includes thinking keep it.
        options = reasoning_options("anthropic", model, "subscription")
        omitted_means_off = (
            thinking is None
            and options is not None
            and options.provider_default == "off"
        )
        if omitted_means_off or (thinking and thinking.get("type") == "disabled"):
            env["MAX_THINKING_TOKENS"] = "0"
        elif thinking and thinking.get("budget_tokens") is not None:
            env["MAX_THINKING_TOKENS"] = str(thinking["budget_tokens"])

        # File + stdin inputs avoid OS command-line limits and shell escaping,
        # even with large system prompts or base64 screenshots on Windows.
        with tempfile.TemporaryDirectory(prefix="craftbot-claude-") as directory:
            root = Path(directory)
            prompt = root / "system.txt"
            prompt.write_text(
                system or "You are a helpful assistant.", encoding="utf-8"
            )
            settings = root / "settings.json"
            settings.write_text('{"disableAllHooks":true}', encoding="utf-8")
            mcp = root / "mcp.json"
            mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
            args = [
                "--print",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--model",
                model,
                "--max-turns",
                str(SCHEMA_MAX_TURNS) if schema else "1",
                "--tools",
                "",
                "--strict-mcp-config",
                "--mcp-config",
                str(mcp),
                "--setting-sources",
                "",
                "--settings",
                str(settings),
                "--no-session-persistence",
                "--disable-slash-commands",
                "--system-prompt-file",
                str(prompt),
            ]
            effort = (output_config or {}).get("effort")
            if effort:
                args.extend(["--effort", effort])
            if schema:
                # The reply is the input of a StructuredOutput call, which
                # the CLI checks against the schema. That tool is part of the
                # request's cached prefix (tools come before the system
                # prompt), so calls with a schema and calls without one (a
                # fold's summary on the same history) do not share a cache.
                args.extend(["--json-schema", json.dumps(schema)])
            from agent_core.core.impl.llm.streaming import current_sink

            sink = current_sink()
            output = _Output()
            if sink is not None:
                # Partial messages only add output lines (the reply's text
                # as it is written); the request the CLI sends is the same.
                args.append("--include-partial-messages")
                returncode = self._run_streamed(
                    args,
                    json.dumps(payload) + "\n",
                    directory,
                    env,
                    sink,
                    output,
                    schema,
                )
            else:
                try:
                    result = claude_code.run_cli(
                        args,
                        input=json.dumps(payload) + "\n",
                        cwd=directory,
                        env_overrides=env,
                        timeout=self.timeout,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Claude Code inference timed out.") from exc
                returncode = result.returncode
                for line in result.stdout.splitlines():
                    event = _event(line)
                    if event is not None:
                        output.add(event)

        final = output.final
        text = _schema_reply(output, returncode) if schema else None
        if text is None:
            if final is None:
                raise RuntimeError(
                    "Claude Code did not return a result. Update the CLI and reconnect "
                    "in Settings using CraftBot's separate Claude profile."
                )
            if returncode or final.get("is_error"):
                detail = final.get("result") or "; ".join(final.get("errors") or [])
                raise RuntimeError(
                    f"Claude Code inference failed: {detail or final.get('subtype', 'unknown error')}"
                )
            text = final.get("result") or ""
        usage = (final or {}).get("usage") or {}
        if schema:
            usage = _context_usage(output, usage)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                cache_creation_input_tokens=usage.get("cache_creation_input_tokens", 0),
                cache_read_input_tokens=usage.get("cache_read_input_tokens", 0),
            ),
        )
