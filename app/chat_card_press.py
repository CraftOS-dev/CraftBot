"""The user pressed a button on a card in the chat (app/chat_cards.py).

A pressed action runs like any other action of the agent: through
``ActionManager.execute_action``, so the security gate, the audit log, the
ledger of irreversible actions and the session's event stream all see it. The
press is the user's approval, for exactly what the card showed
(``gate.approved_on_card``).
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from agent_core.core.event_stream.event import EventType
from agent_core.utils.logger import logger
from app.chat_cards import PRESSABLE, button_inputs, filled, integration_action

# The ledger of irreversible actions found an earlier attempt with these inputs
# that was cut off. It says so once; the next attempt goes through.
_CUT_OFF_BEFORE = "irreversible_uncertain"


def outcome(result: Any) -> Tuple[str, str]:
    """What became of an action, as a card state, and the reason to show."""
    from craftos_integrations.helpers.http import OUTCOME_UNKNOWN

    result = result if isinstance(result, dict) else {}
    if result.get("_idempotent_replay"):
        return "done", "This was already done a moment ago, so it was not done twice."
    if result.get("status") != "error" and "error" not in result:
        return "done", ""
    if result.get("error_code") in (_CUT_OFF_BEFORE, "cancelled"):
        return "unknown", "An earlier try was cut off."
    reason = str(result.get("message") or result.get("error") or "")[:300]
    if result.get("details") == OUTCOME_UNKNOWN:
        return "unknown", reason
    return "failed", reason


async def press(
    data: Dict[str, Any],
    *,
    agent: Any,
    storage: Any,
    run_storage: Callable[..., Awaitable[Any]],
    show: Callable[[Dict[str, Any]], Awaitable[None]],
    reply: Callable[[str, str, str], Awaitable[None]],
) -> None:
    """Handle one press.

    Args:
        data: ``{sessionId, cardId, button, values}``; ``button`` is the
            button's position, or None to discard the card.
        agent: The running agent (its action manager, library and streams).
        storage: The chat storage.
        run_storage: Runs a storage call off the event loop.
        show: Puts a changed card on every client.
        reply: Hands ``(bubble, agent text, session id)`` to the agent as the
            user's message.
    """
    session_id, card_id = data.get("sessionId"), data.get("cardId")
    if not isinstance(session_id, str) or not isinstance(card_id, str):
        return
    card = await run_storage(storage.get_card, session_id, card_id)
    if card is None:
        return

    async def change(status_from: Tuple[str, ...], **state: Any) -> Optional[dict]:
        changed = await run_storage(storage.update_card, card_id, status_from, **state)
        if changed is None:
            # Pressed already (a double click, another window or chat): show
            # what the card holds instead.
            changed = await run_storage(storage.get_card, session_id, card_id)
            if changed is not None:
                await show(changed)
            return None
        await show(changed)
        return changed

    def tell_agent(text: str) -> None:
        agent.event_stream_manager.log(
            "card", text, event_type=EventType.INTERNAL, task_id=session_id
        )

    index = data.get("button")
    title = f' "{card["title"]}"' if card["title"] else ""
    if index is None:
        if await change(PRESSABLE, status="discarded", button=None, error=""):
            tell_agent(f"The user discarded your card{title}; nothing was done.")
        return
    if type(index) is not int or not 0 <= index < len(card["buttons"]):
        return
    button = card["buttons"][index]
    if button["type"] not in ("action", "reply"):
        return

    values, problem = filled(card, button, data.get("values"))
    if problem:
        # Nothing ran: the card stays as it was, with what is missing.
        await change(PRESSABLE, values=values, error=problem)
        return

    if button["type"] == "reply":
        if not await change(PRESSABLE, status="done", button=index, values=values, error=""):
            return
        labels = {p["name"]: p["label"] for p in card["parts"] if p["type"] == "field"}
        answers = [f"{labels[n]}: {values[n]}" for n in button["fields"]]
        await reply(
            "\n".join(answers) or button["label"],
            f"[ON YOUR CARD{title}] {button['label']}" + "".join(f"\n{a}" for a in answers),
            session_id,
        )
        return

    # From here on a second press, in any window or fork, does nothing.
    if not await change(PRESSABLE, status="running", button=index, values=values, error=""):
        return
    try:
        result = await _run(agent, session_id, button, values)
        if (
            card["state"]["status"] == "unknown"
            and result.get("error_code") == _CUT_OFF_BEFORE
        ):
            # The card has already told the user, who pressed again.
            result = await _run(agent, session_id, button, values)
    except Exception as exc:
        logger.exception(f"[CHAT_CARD] {button['action']} did not run")
        result = {"status": "error", "message": str(exc)}
    status, reason = outcome(result)
    await change(("running",), status=status, error=reason)


async def _run(
    agent: Any, session_id: str, button: Dict[str, Any], values: Dict[str, str]
) -> Dict[str, Any]:
    from app.security.gate import approved_on_card

    name = button["action"]
    info, action = integration_action(name), agent.action_library.retrieve_action(name)
    if info is None or action is None:
        return {"status": "error", "message": f"{button['runs']} is no longer available."}
    with approved_on_card(name):
        return await agent.action_manager.execute_action(
            action=action,
            context="",
            event_stream="",
            session_id=session_id,
            input_data=button_inputs(button, values, info.input_schema),
            description=f"{button['label']}, pressed on the card",
        )
