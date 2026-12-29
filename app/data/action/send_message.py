from agent_core import action
from app import edition


@action(
    name="send_message",
    effects=[],
    irreversible=True,
    description=(
        "Use this action to deliver a text update to the user; it is recorded in the "
        "conversation log and event stream. Avoid revealing internal or sensitive "
        "information and do not mention session identifiers. By default this ENDS the "
        "current run: send your message as the only action when you are done (or when "
        "you need the user's answer before you can continue), and the session will wait "
        "for the user's next input. Set continue_work=true ONLY for progress updates "
        "sent while you still have more work to do. Do not use multiple send_message "
        "actions at the same time - combine messages into one. To ASK the user, pass "
        "questions: a set of 1-4 short questions, each with its own one-click answers. "
        "The chat shows them as a question card under your message, so message holds "
        "the context the user needs first (what you found, why you ask) and each "
        "question stays one short sentence. Ask everything you need in ONE set. A set "
        "stays open until the user answers it or writes in the chat instead; while it "
        "is open, a send_message with new questions is NOT delivered."
    ),
    default=True,
    action_sets=["core"],
    parallelizable=True,
    input_schema={
        "message": {
            "type": "string",
            "required": True,
            "example": "Hello, user!",
            "description": (
                f"The chat message to send. {edition.reply_format()} With questions, "
                "this is the context shown in the bubble above them: do NOT repeat "
                "the questions or their answers here."
            ),
        },
        "continue_work": {
            "type": "boolean",
            "required": False,
            "example": False,
            "description": (
                "False (default): this is your final message for now — the run ends and "
                "the session waits for the user. True: this is a progress update and you "
                "will keep working after sending it."
            ),
        },
        "questions": {
            "type": "array",
            "required": False,
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "allow_free_text": {"type": "boolean"},
                    "multi_select": {"type": "boolean"},
                },
            },
            "example": [
                {
                    "question": "Which plan should I set up?",
                    "options": ["Starter", "Pro", "Enterprise"],
                }
            ],
            "description": (
                "Only when you ask the user something: 1-4 questions, asked together "
                "as one set. Each item: question (one short sentence, at most 120 "
                "characters), options (2-5 short answers, under ~8 words each, shown "
                "as one-click buttons), allow_free_text (default true: the user can "
                "also type their own answer; false when only the options are valid), "
                "multi_select (default false: one answer; true: a checklist where the "
                "user ticks every answer that applies). All answers arrive together "
                "as one user message. Omit for non-questions."
            ),
        },
        **edition.card_input(),
    },
    output_schema={
        "status": {
            "type": "string",
            "example": "ok",
            "description": "Indicates the action completed successfully.",
        },
        "end_turn": {
            "type": "boolean",
            "example": True,
            "description": "True when this message ends the current run.",
        },
        "awaiting_answer": {
            "type": "boolean",
            "example": True,
            "description": (
                "True when this message ends the run WITH questions or a card "
                "that waits for the user - i.e. the "
                "run waits for the user's answers, not the agent stopping. "
                "Supervisors must not read it as a surrender."
            ),
        },
    },
    test_payload={
        "message": "Hello, user!",
        "continue_work": False,
        "simulated_mode": True,
    },
    icon="MessageSquare",
)
async def send_message(input_data: dict) -> dict:
    import asyncio

    from agent_core.core.session import MAIN_SESSION_ID
    from app.chat_cards import make_card, waits
    from app.chat_questions import (
        normalize_questions,
        open_question_sets,
        refuse_new_set,
    )

    message = input_data["message"]
    continue_work = bool(input_data.get("continue_work", False))
    simulated_mode = input_data.get("simulated_mode", False)
    # Extract session_id injected by ActionManager for multi-session isolation
    session_id = input_data.get("_session_id")
    try:
        questions = normalize_questions(input_data.get("questions"))
        card = None
        if input_data.get("card"):
            if questions:
                raise ValueError("Send questions or a card, not both.")
            card = await asyncio.to_thread(make_card, input_data["card"])
            if waits(card) and not simulated_mode:
                from app.security.gate import gate

                run = gate.runs.get(session_id)
                if not run.interactive or run.remote_platform:
                    raise ValueError(
                        "Nobody is at the CraftBot window to press a button in this "
                        "run. Call the action itself, or send the message without "
                        "the button."
                    )
    except ValueError as exc:
        return {
            "status": "error",
            "message": f"Not sent: {exc}",
            "end_turn": False,
        }

    # In simulated mode, skip the actual interface call for testing
    if not simulated_mode:
        import app.internal_action_interface as internal_action_interface

        if questions:
            target = session_id or MAIN_SESSION_ID
            still_open = await asyncio.to_thread(open_question_sets, target)
            if still_open:
                return {
                    "status": "error",
                    "message": refuse_new_set(target, still_open),
                    "end_turn": False,
                }

        await internal_action_interface.InternalActionInterface.do_chat(
            message,
            session_id=session_id,
            continue_work=continue_work,
            questions=questions,
            card=card,
        )

    # Return 'success' for test compatibility, but keep 'ok' in production if needed
    status = "success" if simulated_mode else "ok"
    ends_run = not continue_work
    return {
        "status": status,
        "end_turn": ends_run,
        # Parking on questions is not the same as stopping. Asking questions
        # is the agent SAYING it expects an answer, so the distinction comes
        # from the agent's own declared intent rather than from anyone
        # guessing at the prose. App-task completion also uses this flag to
        # distinguish waiting for input from a finished response.
        "awaiting_answer": bool(ends_run and (questions or (card and waits(card)))),
    }
