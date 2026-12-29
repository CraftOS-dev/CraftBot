from agent_core import action


@action(
    name="show_card",
    effects=[],
    irreversible=True,
    description=(
        "Reply with a ready-made card under a short message. Before any final "
        "send_message, check the types below: when one fits the answer, use this "
        "INSTEAD, also when the user did not ask for a card. It ENDS the run, so use "
        "it alone. Do not repeat the card's content in message; put caveats there. "
        "Types and their data:\n"
        "- numbers: the answer is mainly 1-4 figures (a calculation, price, total or "
        "statistic). {title?, items: [{label, value, "
        "note?, trend?: up|down}]}\n"
        "- comparison: the user asks which of 2-3 options to take, or how they differ. {title?, options: "
        "[name], rows: [{label, values: one per option (text or true/false), best?: "
        "option name(s)}], pick?: option name, reason?}. At most 6 rows. Set pick "
        "and reason only when you know what the user needs.\n"
        "- email: the user wants to write or send an email. {to?, subject?, body?}. "
        "Show it at once with what you know, also when that is nothing: the user "
        "fills in and edits the rest and presses Send on the card, which sends it. So "
        "do not ask for details or call send_gmail first. Leave out what you do not "
        "know. Not for attachments or many emails.\n"
        "- event: the same for a calendar event. {name?, date?: YYYY-MM-DD, start?: "
        "HH:MM, end?: HH:MM, people?: emails}\n"
        "- message: the same for a chat message or social post. {app, to?, text?, "
        "post?: true for a public post}. Pressing Send gives it back to you as 'Send "
        "this on ...' or 'Post this on ...': then send it, without another card.\n"
        "- chart: a trend, or 3+ numbers to compare. {title?, kind: bar|line, labels, "
        "values: numbers, prefix?, suffix?, x_label?, y_label?: axis names}\n"
        "- table: 3+ rows of data. {title?, columns, rows}\n"
        "- links: web pages to open. {title?, items: [{title, url, note?}]}\n"
        "- issue: one GitHub or Jira item. {app: github|jira, key?, title, url, "
        "state: open|progress|done|closed, note?}\n"
        "- form: you need 2+ details before you can go on. {title?, fields: [{label, "
        "kind?: text|number|date|select, options?, value?}]}. Never for secrets.\n"
        "- connect: the task needs an app that is not connected. {app: integration "
        "id, reason}\n"
        "- mascot: only for a real milestone or a failure. {mood: happy|sorry|"
        "thinking}"
    ),
    default=True,
    action_sets=["core"],
    parallelizable=False,
    input_schema={
        "message": {
            "type": "string",
            "required": True,
            "example": "Plan A fits you better.",
            "description": "One or two short sentences shown above the card.",
        },
        "type": {
            "type": "string",
            "required": True,
            "enum": [
                "numbers",
                "comparison",
                "email",
                "event",
                "message",
                "chart",
                "table",
                "links",
                "issue",
                "form",
                "connect",
                "mascot",
            ],
            "example": "numbers",
            "description": "The card to show.",
        },
        "data": {
            "type": "object",
            "required": True,
            "example": {"items": [{"label": "Monthly payment", "value": "$210"}]},
            "description": "The card's data, as listed for its type.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "ok"},
        "end_turn": {"type": "boolean", "example": True},
    },
    test_payload={
        "message": "Here it is.",
        "type": "numbers",
        "data": {"items": [{"label": "Total", "value": "42"}]},
        "simulated_mode": True,
    },
    icon="LayoutTemplate",
)
async def show_card(input_data: dict) -> dict:
    # CraftBot executes the serialized function body in a fresh namespace.
    from app.chat_cards import make_card

    message = input_data.get("message")
    simulated_mode = input_data.get("simulated_mode", False)
    try:
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message is missing.")
        card = make_card(input_data.get("type"), input_data.get("data"))
    except ValueError as exc:
        return {
            "status": "error",
            "message": f"Card not shown: {exc} Fix it, or answer with send_message.",
            "end_turn": False,
        }

    if not simulated_mode:
        import app.internal_action_interface as internal_action_interface

        await internal_action_interface.InternalActionInterface.do_chat(
            message,
            session_id=input_data.get("_session_id"),
            ui_artifact=card,
        )
    return {"status": "success" if simulated_mode else "ok", "end_turn": True}
