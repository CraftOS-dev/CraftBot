from agent_core import action


@action(
    name="wait",
    effects=[],
    description="Pause for a specified duration. Useful for waiting for UI elements to load or introducing delays in workflows. It runs in the background: the call returns a task_id at once and you are notified when the time is up. To pause until then, do what its handle says (end your turn, or task_output with block=true in a sub-agent). It ends early when the user sends a message in the chat (read it before going on).",
    mode="ALL",
    action_sets=["core"],
    parallelizable=False,
    input_schema={
        "seconds": {
            "type": "number",
            "required": False,
            "example": 2.0,
            "description": "Duration to wait in seconds (max 60 seconds).",
        }
    },
    output_schema={
        "status": {
            "type": "string",
            "example": "success",
            "description": "'success' or 'error'.",
        },
        "waited_seconds": {"type": "number", "description": "Actual seconds waited."},
        "message": {
            "type": "string",
            "description": "Error message if status is 'error'; why the wait ended early otherwise.",
        },
    },
    test_payload={"seconds": 0.1, "simulated_mode": True},
    background="always",
    display_param="seconds",
    icon="Timer",
)
def wait(input_data: dict) -> dict:
    import time

    simulated_mode = input_data.get("simulated_mode", False)
    seconds = input_data.get("seconds", 1.0)

    try:
        seconds = float(seconds)
    except (ValueError, TypeError):
        return {
            "status": "error",
            "waited_seconds": 0,
            "message": "seconds must be a number.",
        }

    if seconds < 0:
        return {
            "status": "error",
            "waited_seconds": 0,
            "message": "seconds must be non-negative.",
        }

    if seconds > 60:
        return {
            "status": "error",
            "waited_seconds": 0,
            "message": "Maximum wait time is 60 seconds.",
        }

    if simulated_mode:
        return {"status": "success", "waited_seconds": seconds}

    from agent_core.core.impl.action.background import current_task
    from app.internal_action_interface import InternalActionInterface

    # In short slices: a message the user sends in the chat ends the wait,
    # so the agent reads it, and a stop of its background task (task_stop)
    # frees its thread at once (the stop reports the end).
    task = current_task()
    session_id = input_data.get("_session_id")
    started = time.monotonic()
    try:
        while True:
            if task is not None and task.cancelled():
                return {
                    "status": "success",
                    "waited_seconds": round(time.monotonic() - started, 2),
                }
            if InternalActionInterface.user_message_waiting(session_id):
                return {
                    "status": "success",
                    "waited_seconds": round(time.monotonic() - started, 2),
                    "message": "The user sent a message in the chat, so the "
                    "wait ended early. Read it and do what it says.",
                }
            left = seconds - (time.monotonic() - started)
            if left <= 0:
                return {"status": "success", "waited_seconds": seconds}
            time.sleep(min(0.25, left))
    except Exception as e:
        return {"status": "error", "waited_seconds": 0, "message": str(e)}
