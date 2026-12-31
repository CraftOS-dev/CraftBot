"""The security gate every action passes through (ActionManager hook).

Decisions use what an action declares (its ``effects`` and
``result_source``), never its name or the text of its arguments:

- With Auto mode on (the default) the gate only records where results came
  from, so behaviour and speed are what they were before security levels.
  When "Review risky commands" is also on (Enhanced), a reviewer model
  checks every command that is risky or not read-only before it runs.
- With Auto mode off, an action whose effects the policy lists, or any
  action with an effect once the run has read untrusted content, waits for
  the user's approval on a card in the CraftBot window or terminal.
- When the owner is writing from a chat app, the approval is asked in that
  chat, and the agent's text reply to that chat needs none (owner_chat.py).
- A run nobody started live (a schedule, a background check, an Agent App
  request) is asked in the CraftBot window if one is open and in the chat
  app the owner last wrote from.
- When nobody can be asked, the action is refused and the agent is told
  why, so it can tell the user.

An action that declares nothing is treated by what it is:

- an integration's action changes the outside service when its developer
  marked it irreversible or not parallelizable (the framework's marker for
  writes), and otherwise only reads from it;
- any other undeclared action is code the agent can run, so it counts as
  ``execute``.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, FrozenSet, Iterator, Optional

from agent_core.utils.logger import logger
from app.security import audit
from app.security.approvals import ApprovalBroker, Decision, broker as default_broker
from app.security.content import RunRegistry, runs as default_runs, wrap_untrusted
from app.security.owner_chat import is_reply
from app.security.policy import (
    ContentSource,
    Effect,
    SecurityPolicy,
    get_policy,
)
from app.triggers.sources import TriggerSource

_DENIAL_LIMIT = 3

# What started a run nobody started live, as the refusal names it.
_STARTED_BY = {
    TriggerSource.SCHEDULED.value: "a scheduled task",
    TriggerSource.SCHEDULED_ONCE.value: "a scheduled task",
    TriggerSource.SCHEDULED_IMMEDIATE.value: "a scheduled task",
    TriggerSource.CRON_JOB.value: "a cron job",
    TriggerSource.PROACTIVE_HEARTBEAT.value: "CraftBot's regular background check",
    TriggerSource.PROACTIVE_PLANNER.value: "CraftBot's planner",
    TriggerSource.MEMORY.value: "CraftBot's memory upkeep",
    TriggerSource.AGENT_APP_APP_REQUEST.value: "an Agent App",
    TriggerSource.FRAMEWORK_WORKFLOW.value: "an Agent App",
    TriggerSource.FRAMEWORK_TASK.value: "an Agent App",
}

# What the agent does with an action nobody could approve: nothing is left
# waiting, so the user hears it from the agent.
_TELL_USER = (
    "Nothing is waiting for an answer. Tell the user it was not run and why; "
    "turning Auto mode on in Settings > Security lets actions like this run "
    "without approval."
)

# Inputs that hold the command an EXECUTE action runs: a shell command, or
# a PowerShell script (always read as Windows).
COMMAND_KEYS = ("command", "script")
_WINDOWS_ONLY_KEYS = frozenset({"script"})

# What a third party's run may still do when the owner allowed replies to
# that contact; the integration limits it to replying (telegram_feedback.py).
_AUTO_REPLY_EFFECTS = frozenset({Effect.SEND_EXTERNAL})


def _command_input(input_data: Dict[str, Any]):
    for key in COMMAND_KEYS:
        value = input_data.get(key)
        if isinstance(value, str) and value.strip():
            return key, value
    return None, None


def command_of(input_data: Dict[str, Any]) -> Optional[str]:
    return _command_input(input_data)[1]


def _read_only(key: str, command: str, input_data: Dict[str, Any], windows: bool) -> bool:
    """Whether the command only reads (read_only.py), for the shell that
    runs it: PowerShell for a script, cmd.exe on Windows, else a POSIX shell."""
    from app.security.read_only import is_read_only

    if key in _WINDOWS_ONLY_KEYS:
        shell = "powershell"
    else:
        shell = "cmd" if windows else "posix"
    return is_read_only(command, shell=shell, env=input_data.get("env"))


# What "allow for this session" covers, as the card describes it.
GRANT_COMMAND, GRANT_FILES, GRANT_ACTION = "command", "files", "action"


def grant_scope(effects: FrozenSet[Effect], input_data: Dict[str, Any]) -> str:
    if command_of(input_data) is not None:
        return GRANT_COMMAND
    if effects == {Effect.WRITE_FILES}:
        return GRANT_FILES
    return GRANT_ACTION


def grant_key(action: Any, input_data: Dict[str, Any], effects: FrozenSet[Effect] = frozenset()) -> str:
    """What "allow for this session" covers: for a command, that exact
    command in that folder; for an action
    that only changes files, every file change; otherwise the action."""
    scope = grant_scope(effects, input_data)
    if scope == GRANT_FILES:
        return "effect:write_files"
    command = command_of(input_data)
    if scope == GRANT_ACTION:
        return action.name
    cwd = input_data.get("cwd") or input_data.get("working_directory") or ""
    digest = hashlib.sha256(json.dumps([command, str(cwd)]).encode("utf-8")).hexdigest()
    return f"{action.name}:{digest}"


def effects_of(action: Any) -> FrozenSet[Effect]:
    declared = getattr(action, "effects", None)
    if declared is not None:
        result = set()
        for value in declared:
            try:
                result.add(Effect(value))
            except ValueError:
                # An effect this version does not know is still an effect:
                # treat it as the most general one rather than as none.
                result.add(Effect.EXECUTE)
        return frozenset(result)
    if getattr(action, "integration", None):
        if getattr(action, "irreversible", False) or not getattr(
            action, "parallelizable", True
        ):
            return frozenset({Effect.SEND_EXTERNAL})
        return frozenset()
    if getattr(action, "irreversible", False):
        return frozenset({Effect.SEND_EXTERNAL})
    return frozenset({Effect.EXECUTE})


def result_source_of(action: Any) -> ContentSource:
    declared = getattr(action, "result_source", None)
    if declared:
        try:
            return ContentSource(declared)
        except ValueError:
            return ContentSource.NETWORK
    if getattr(action, "integration", None):
        return ContentSource.NETWORK
    return ContentSource.LOCAL


# Added to a result in which values were masked, so the agent does not save
# the masks over the real values.
MASKED_NOTE = (
    "Some values here were hidden as [REDACTED] (Settings > Security). Never "
    "write a [REDACTED] value into a file; leave those parts as they are."
)


def _redact_rendered(rendered: str) -> str:
    """Mask secret-shaped text in an action's result before the model sees
    it. Each string in the JSON result is masked on
    its own, so line-based rules see real lines."""
    from app.security.output_redact import redact_secrets

    try:
        data = json.loads(rendered)
    except ValueError:
        masked = redact_secrets(rendered)
        return masked if masked == rendered else f"{masked}\n\n({MASKED_NOTE})"

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return redact_secrets(value)
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    cleaned = walk(data)
    if cleaned == data:
        return rendered
    if isinstance(cleaned, dict):
        cleaned["note"] = MASKED_NOTE
    else:
        cleaned = {"result": cleaned, "note": MASKED_NOTE}
    return json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))


def _file_refusal(action: Any, input_data: Dict[str, Any]) -> str:
    """Why an action that sends local files out may not send these, or "".
    The file guard (Settings > Security > Files) applies to the files it
    declares (``file_params``), as it does to the file tools."""
    params = getattr(action, "file_params", None)
    if not params:
        return ""
    from app.security.paths import check_file_access

    for param in params:
        value = input_data.get(param)
        for path in value if isinstance(value, list) else [value]:
            if isinstance(path, str) and path.strip():
                refused = check_file_access(path, write=False)
                if refused:
                    return refused
    return ""


# The action whose button the user just pressed on a card. The card listed
# everything it sends (app/chat_cards.py), so the press is the approval.
_pressed: ContextVar[Optional[str]] = ContextVar("pressed_on_card", default=None)


@contextmanager
def approved_on_card(action_name: str) -> Iterator[None]:
    """Run ``action_name`` inside as approved by the user: not asked again,
    and recorded in the audit log whatever Auto mode is set to."""
    token = _pressed.set(action_name)
    try:
        yield
    finally:
        _pressed.reset(token)


def _blocked(message: str, code: str) -> Dict[str, Any]:
    return {"status": "error", "error": message, "error_code": code}


class SecurityGate:
    def __init__(
        self,
        approvals: Optional[ApprovalBroker] = None,
        run_registry: Optional[RunRegistry] = None,
    ) -> None:
        self.approvals = approvals or default_broker
        self.runs = run_registry or default_runs

    # ── before an action ──

    async def review(
        self, action: Any, input_data: Dict[str, Any], *, session_id: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        policy = get_policy()
        refused = _file_refusal(action, input_data)
        if refused:
            return _blocked(
                f"Not run: {action.display_name} would send a protected file. {refused}",
                "file_protected",
            )
        if _pressed.get() == action.name:
            self._audit(
                policy, action, effects_of(action), "user_pressed_card", session_id or ""
            )
            return None
        if not policy.gate_needed:
            return None

        run = self.runs.get(session_id)
        param = getattr(action, "address_param", None)
        if policy.limit_third_party_runs and run.third_party and param and input_data.get(param):
            # Whatever goes into the address reaches that site, so a run a
            # third party started could send the user's data out in it.
            self._audit(policy, action, frozenset(), "refused_run_limit", run.session_id or session_id or "")
            return _blocked(
                f"Not run: {action.display_name}. This run was started by a message "
                f"from a third party, so it may not open web addresses (Settings > "
                f"Security). If the user should know, tell them with send_message.",
                "run_limited",
            )

        effects = effects_of(action)
        if not effects:
            return None
        # A sub-agent shares its chat's run: approvals show and are granted
        # in that chat.
        session = run.session_id or session_id or ""
        if (
            Effect.SEND_EXTERNAL in effects
            and run.owner_chat is not None
            and is_reply(action, input_data, run.owner_chat)
        ):
            # A text reply to the chat the owner wrote from reaches only them.
            effects = effects - {Effect.SEND_EXTERNAL}
            if not effects:
                return None
        if Effect.WRITE_FILES in effects and run.source == TriggerSource.MEMORY.value:
            # CraftBot's own memory upkeep saves its memory files; the file
            # guard and the memory guard still apply to what it writes.
            effects = effects - {Effect.WRITE_FILES}
            if not effects:
                return None

        limited = self._run_limit(policy, run, effects)
        if limited:
            self._audit(policy, action, effects, "refused_run_limit", session)
            return _blocked(
                f"Not run: {action.display_name}. {limited} (Settings > "
                f"Security). If the user should know, tell them with send_message.",
                "run_limited",
            )

        key, command, risk, windows = None, None, None, False
        if policy.check_commands and Effect.EXECUTE in effects:
            key, command = _command_input(input_data)
            if command:
                from app.security.command_review import find_risk

                windows = os.name == "nt" or key in _WINDOWS_ONLY_KEYS
                risk = find_risk(command, windows=windows)

        if not policy.gate_active:
            # The reviewer model stands in for the user on a flagged command
            # and on every command that is not read-only, so the shell
            # cannot change CraftBot's own security unreviewed.
            if command and (risk or not _read_only(key, command, input_data, windows)):
                return await self._review_by_model(
                    policy, action, effects, input_data, run, session, command, risk,
                    windows=windows, stream_id=session_id,
                )
            return None

        if risk:
            reason, detail = "risky_command", risk
        elif effects & policy.approval_effects:
            reason, detail = "high_risk", ""
        elif policy.ask_after_untrusted and run.tainted:
            reason, detail = "untrusted_content", run.taint_reason
        else:
            return None
        return await self._ask_user(
            policy, action, effects, input_data, run, session,
            reason=reason, detail=detail, because="Auto mode is off", tell=_TELL_USER,
        )

    async def _ask_user(
        self, policy, action, effects, input_data, run, session: str, *,
        reason: str, detail: str, because: str, tell: str,
    ) -> Optional[Dict[str, Any]]:
        """Ask the user on the card, and in their chat app when there is one.
        None when allowed, else the refusal. ``because``: why they are asked;
        ``tell``: what the agent should do when nobody can be asked."""
        grant = grant_key(action, input_data, effects)
        if self.approvals.is_granted(session, grant):
            self._audit(policy, action, effects, "allowed_by_session_grant", session)
            return None

        effect_names = sorted(e.value for e in effects)
        chat = self._approval_chat(run)
        unavailable = self._why_unanswerable(run, chat)
        if unavailable:
            self._audit(policy, action, effects, "refused_no_reviewer", session)
            return _blocked(
                f"Not run: {action.display_name} needs the user's approval "
                f"because {because}, but {unavailable}. {tell}",
                "approval_unavailable",
            )

        decision = await self.approvals.request(
            session_id=session,
            action_name=action.name,
            action_display_name=action.display_name,
            effects=effect_names,
            reason=reason,
            reason_detail=detail,
            inputs=input_data,
            timeout_s=policy.approval_timeout_s,
            grant_key=grant,
            grant_scope=grant_scope(effects, input_data),
            command_keys=COMMAND_KEYS,
            chat=chat,
        )
        if decision == Decision.UNDELIVERED:
            self._audit(policy, action, effects, "refused_no_reviewer", session)
            return _blocked(
                f"Not run: {action.display_name} needs the user's approval "
                f"because {because}, but the request could not be sent "
                f"to them on {chat.platform}. {tell}",
                "approval_unavailable",
            )
        self._audit(policy, action, effects, f"user_{decision.value}", session)
        if decision.allowed:
            return None

        denials = self.approvals.consecutive_denials(session)
        if decision == Decision.TIMEOUT:
            message = (
                f"Not run: the user did not approve {action.display_name} in time."
            )
        else:
            message = f"Not run: the user denied {action.display_name}."
        if denials >= _DENIAL_LIMIT:
            message += (
                f" The user has refused {denials} actions in a row: stop and "
                f"ask them how they want to proceed instead of trying again."
            )
        else:
            message += " Do not retry it; ask the user if unsure."
        return _blocked(message, "approval_denied")

    @staticmethod
    def _run_limit(policy: SecurityPolicy, run, effects: FrozenSet[Effect]) -> str:
        """Why this run may not take an action with these effects, or ""."""
        if policy.limit_third_party_runs and run.third_party:
            allowed = _AUTO_REPLY_EFFECTS if run.auto_reply else frozenset()
            if effects - allowed:
                return (
                    "This run was started by a message from a third party, so "
                    "it may only read and notify the user"
                )
        return ""

    async def _review_by_model(
        self, policy, action, effects, input_data, run, session: str, command: str,
        risk: Optional[str], *, windows: bool, stream_id: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """Auto mode on: a reviewer model decides on a command that is risky
        or not read-only. When it wants the user's
        decision or could not decide, the user is asked. ``stream_id``: the
        acting session, whose recent activity the reviewer sees."""
        from app.security.command_review import review_with_model

        verdict, why = await review_with_model(
            command,
            risk,
            cwd=input_data.get("cwd") or input_data.get("working_directory"),
            session_id=stream_id,
            windows=windows,
        )
        if verdict == "allow":
            self._audit(policy, action, effects, "allowed_by_reviewer", session)
            return None
        undecided = f"the command reviewer could not decide ({why})"
        if verdict == "ask":
            self._audit(policy, action, effects, "reviewer_asked_user", session)
            return await self._ask_user(
                policy, action, effects, input_data, run, session,
                reason="risky_command",
                detail=f"{risk}; {undecided}" if risk else undecided,
                because=f"it looks risky ({risk}) and {undecided}" if risk else undecided,
                tell=(
                    "This is not a judgement on the command. Nothing is waiting "
                    "for an answer. Tell the user it was not run and why; they "
                    "can run it themselves."
                ),
            )
        self._audit(policy, action, effects, "refused_by_reviewer", session)
        refused = f"{risk}, and the command reviewer refused it" if risk else "the command reviewer refused it"
        return _blocked(
            f"Not run: {refused} ({why}). "
            f"Do not try another way; ask the user to run it themselves if it "
            f"is really needed.",
            "command_refused",
        )

    def _approval_chat(self, run):
        """The chat app chat an approval is also asked in: the private chat
        the owner is writing from, or else the one they last wrote from (for
        a run nobody started live, or the owner writing in a group)."""
        if run.owner_chat is not None:
            return run.owner_chat
        if not run.interactive or run.remote_platform:
            return self.runs.last_owner_chat()
        return None

    def _why_unanswerable(self, run, chat) -> str:
        in_chat = chat is not None and self.approvals.chat_available()
        if run.remote_platform:
            if in_chat:
                return ""  # asked in the chat the owner is writing from
            return (
                f"the user is writing from {run.remote_platform}, where "
                f"CraftBot cannot ask them"
            )
        if not run.interactive:
            if in_chat or self.approvals.ui_available():
                return ""
            started_by = _STARTED_BY.get(run.source, "a background task")
            return (
                f"this run was started by {started_by} while no CraftBot "
                f"window or terminal is open and the user has not written "
                f"from a chat app to ask them in"
            )
        if not self.approvals.ui_available():
            return "no CraftBot window or terminal is open to approve it"
        return ""

    # ── after an action ──

    def after(self, action: Any, rendered_output: str, *, session_id: Optional[str]) -> str:
        if get_policy().redact_tool_output:
            rendered_output = _redact_rendered(rendered_output)
        if result_source_of(action) != ContentSource.NETWORK:
            return rendered_output
        self.runs.mark_tainted(
            session_id, f"the result of {getattr(action, 'display_name', action.name)}"
        )
        return wrap_untrusted(rendered_output, action.name)

    # ── audit ──

    @staticmethod
    def _audit(
        policy: SecurityPolicy, action: Any, effects, outcome: str, session_id: str
    ) -> None:
        try:
            audit.record(
                "action_approval",
                outcome=outcome,
                action=action.name,
                effects=sorted(e.value for e in effects),
                session_id=session_id,
            )
        except Exception as exc:
            logger.warning(f"[SECURITY] Audit write failed: {exc}")


gate = SecurityGate()


def forget_session(session_id: str) -> None:
    """A chat was cleared or deleted: its pending approvals end, and its
    session approvals and run state go with it."""
    gate.approvals.clear_session(session_id)
    gate.runs.forget(session_id)
