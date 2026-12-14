"""Scripted model + recording LLM for the browser-agent benchmark.

A task is a generator. It yields one *turn* at a time: a list of intents such
as ``click("Lamp Model 3")``. After the turn has run, it is sent the latest
page view. Intents name their element by **label**. ``Policy`` resolves the
label to an element number in the latest page view of the request it
answers, so a task survives any renumbering or format change of the page
view (JSON-escaped or plain text).

- ``chains=False``: a turn's intents are sent one per request, each resolved
  on the page view that request carries. This is today's one browser action
  per reply.
- ``chains=True``: the whole turn is sent in one reply, every intent
  resolved on the page view before the chain.

``BenchLLM`` answers ``generate_response_with_session_async`` like the real
session path does. It keeps each run's ``[user, assistant, …]`` history and
measures every request as the provider would receive it: the system prompt,
the whole history and the new user turn. It also applies
``redact_session_history`` when the router asks for it.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, Callable, Dict, Generator, List, Optional, Tuple

from agent_core.utils.token import count_tokens

ELEMENT_RE = re.compile(r"\[(\d+)\] ([\w:-]+) \"([^\"]*)\"")
EVENT_SPLIT_RE = re.compile(r"(?m)^\d\d:\d\d:\d\d \[")
NEXT_OFFSET_RES = (
    re.compile(r"next_text_offset\"?\s*[:=]\s*(\d+)"),
    re.compile(r"text_offset=(\d+)"),
)

Intent = Dict[str, Any]
Turn = List[Intent]
Task = Generator[Turn, "Page", None]


# ── intents ─────────────────────────────────────────────────────────────────


def nav(url: str) -> Intent:
    return {"action": "mini_browser_navigate", "params": {"url": url}}


def click(label: str, kind: Optional[str] = None) -> Intent:
    return {"action": "mini_browser_click", "label": label, "kind": kind, "params": {}}


def typ(label: str, text: str, submit: bool = False) -> Intent:
    return {
        "action": "mini_browser_type",
        "label": label,
        "params": {"text": text, "submit": submit},
    }


def select(label: str, value: str) -> Intent:
    return {
        "action": "mini_browser_select_option",
        "label": label,
        "params": {"value": value},
    }


def read(text_offset: int = 0) -> Intent:
    params: Dict[str, Any] = {}
    if text_offset:
        params["text_offset"] = text_offset
    return {"action": "mini_browser_read", "params": params}


def wait(text: str) -> Intent:
    return {"action": "mini_browser_wait", "params": {"text": text, "timeout_ms": 5000}}


def tabs_new(url: str) -> Intent:
    return {"action": "mini_browser_tabs", "params": {"action": "new", "url": url}}


def script(steps: List[Dict[str, Any]]) -> Intent:
    return {"action": "mini_browser_script", "params": {"steps": steps}}


def end(result: Optional[str], ok: bool = True) -> Intent:
    return {
        "action": "sub_task_end",
        "params": {
            "status": "completed" if ok and result else "failed",
            "result": result or "nothing found",
        },
    }


# ── page views ──────────────────────────────────────────────────────────────


class Page:
    """The latest page view a request carries, in whatever format."""

    def __init__(self, text: str) -> None:
        self.text = text.replace('\\"', '"').replace("\\n", "\n")
        self.elements: List[Tuple[int, str, str]] = [
            (int(n), kind, label) for n, kind, label in ELEMENT_RE.findall(self.text)
        ]

    def find(self, label: str, kind: Optional[str] = None) -> int:
        def fits(k: str) -> bool:
            return kind is None or k.startswith(kind)

        for n, k, text in self.elements:
            if text == label and fits(k):
                return n
        for n, k, text in self.elements:
            if label.lower() in text.lower() and fits(k):
                return n
        raise LookupError(f"no element labelled {label!r} in the page view")

    def has(self, label: str, kind: Optional[str] = None) -> bool:
        try:
            self.find(label, kind)
            return True
        except LookupError:
            return False

    def search(self, pattern: str) -> Optional[str]:
        match = re.search(pattern, self.text)
        return match.group(1) if match else None

    def next_offset(self) -> Optional[int]:
        for pattern in NEXT_OFFSET_RES:
            found = pattern.findall(self.text)
            if found:
                return int(found[-1])
        return None


def latest_page(prompt: str) -> Optional[Page]:
    """The newest action result in ``prompt`` that carries a page view."""
    segments = EVENT_SPLIT_RE.split(prompt)
    for segment in reversed(segments):
        if not segment.startswith("action_end]"):
            continue
        page = Page(segment)
        if page.elements or "url" in page.text:
            return page
    return None


# ── the scripted model ──────────────────────────────────────────────────────


class Policy:
    """Answers one sub-agent run's requests from a task generator."""

    def __init__(self, task: Task, *, chains: bool = False) -> None:
        self.task = task
        self.chains = chains
        self.pending: Turn = []
        self.page = Page("")
        self.started = False
        self.done = False
        self.error: Optional[str] = None
        self.turns = 0

    def _next_turn(self) -> Turn:
        if not self.started:
            self.started = True
            return next(self.task)
        return self.task.send(self.page)

    def _resolve(self, intent: Intent) -> Dict[str, Any]:
        params = dict(intent.get("params") or {})
        if intent.get("label"):
            params["element_id"] = self.page.find(intent["label"], intent.get("kind"))
        return {"action_name": intent["action"], "parameters": params}

    def __call__(self, prompt: str) -> str:
        page = latest_page(prompt)
        if page is not None:
            self.page = page
        try:
            if not self.pending:
                self.pending = list(self._next_turn())
                self.turns += 1
            batch = self.pending if self.chains else self.pending[:1]
            actions = [self._resolve(intent) for intent in batch]
            self.pending = self.pending[len(batch) :]
        except (LookupError, StopIteration) as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            actions = [self._resolve(end(self.error, ok=False))]
            self.pending = []
        if any(a["action_name"] == "sub_task_end" for a in actions):
            self.done = True
        return json.dumps({"reasoning": "Bench step.", "actions": actions})


# ── the recording LLM ───────────────────────────────────────────────────────


class BenchLLM:
    """The session-path surface the router and sub-agent runner use, with a
    ``Policy`` per sub-agent run, and per-request size accounting."""

    def __init__(self) -> None:
        self.policies: Dict[str, Callable[[str], str]] = {}
        self.system: Dict[str, str] = {}
        self.history: Dict[str, List[List[Any]]] = {}  # [text, tokens]
        self.requests: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.redactions: Dict[str, int] = defaultdict(int)
        self.caches: Dict[str, str] = {}

    # session bookkeeping
    def create_session_cache(self, task_id, call_type, system_prompt):
        self.caches[task_id] = system_prompt
        return task_id

    def has_session_cache(self, task_id, call_type):
        return task_id in self.caches

    def reset_session_history(self, task_id, call_type):
        self.history.pop(task_id, None)

    def fits_context(self, task_id, call_type, system_prompt, pending):
        return True

    def input_budget(self):
        return 1_000_000

    def session_turn_recorded(self, task_id, call_type):
        return True

    def checkpoint_session(self, *args, **kwargs):
        pass

    def end_all_session_caches(self, task_id):
        self.caches.pop(task_id, None)

    def generate_side_response_with_session(self, *args, **kwargs):
        return '{"summary": "bench summary"}'

    def generate_response(self, *args, **kwargs):
        return "bench summary"

    def redact_session_history(self, task_id, call_type, stubs) -> int:
        """Mirror of LLMInterface.redact_session_history on this history."""
        from agent_core.core.impl.llm.redaction import redact_text

        changed = 0
        for message in self.history.get(task_id, []):
            new = redact_text(message[0], stubs)
            if new != message[0]:
                message[0] = new
                message[1] = count_tokens(new)
                changed += 1
        self.redactions[task_id] += changed
        return changed

    async def generate_response_with_session_async(
        self,
        task_id,
        call_type,
        user_prompt,
        system_prompt_for_new_session=None,
        prompt_name=None,
        call_metadata=None,
    ):
        if system_prompt_for_new_session:
            self.system[task_id] = system_prompt_for_new_session
        system = self.system.get(task_id, "")
        history = self.history.setdefault(task_id, [])
        prompt_tokens = count_tokens(user_prompt)
        history_chars = sum(len(m[0]) for m in history)
        history_tokens = sum(m[1] for m in history)
        system_tokens = count_tokens(system)
        self.requests[task_id].append(
            {
                "kind": (call_metadata or {}).get("request"),
                "system_chars": len(system),
                "history_chars": history_chars,
                "prompt_chars": len(user_prompt),
                "input_chars": len(system) + history_chars + len(user_prompt),
                "input_tokens": system_tokens + history_tokens + prompt_tokens,
                "prompt_tokens": prompt_tokens,
            }
        )
        reply = self.policies[task_id](user_prompt)
        history.append([user_prompt, prompt_tokens])
        history.append([reply, count_tokens(reply)])
        return reply
