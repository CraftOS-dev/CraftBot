from agent_core import action

# The agent's controls for its background tasks (agent_core/core/impl/action/
# background.py): a task notifies the session when
# it ends, so these read, stop or talk to a task. In a chat none of them is
# needed to wait for one (ending the turn waits); a sub-agent waits with
# task_output (block). A chat's agent reaches its sub-agents' tasks too
# (BackgroundTasks.get / tasks), as the chat's task list shows them.
#
# Every top-level def here is an @action handler: the executor runs the
# extracted source of one handler, so a sibling helper def would not exist
# at run time. Imports stay inside the functions.


@action(
    name="task_list",
    effects=[],
    description=(
        "List this session's background tasks, those of the sub-agents it "
        "spawned included: the running ones, then the recently ended ones, "
        "each with its task_id, the session that started it, action, state "
        "(running, completed, failed, stopped, interrupted), runtime and "
        "whether its run waits for it. The other task_* actions reach the "
        "same tasks."
    ),
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    input_schema={},
    output_schema={
        "status": {"type": "string", "example": "success"},
        "tasks": {
            "type": "array",
            "description": "One entry per task: task_id, session_id (this "
            "session, or the sub-agent that started it), action, state, "
            "wait_for_result, runtime_seconds, detail (its latest status line), "
            "output_file.",
        },
    },
    test_payload={"simulated_mode": True},
    display_param=None,
    icon="ListChecks",
)
def task_list(input_data: dict) -> dict:
    if input_data.get("simulated_mode"):
        return {"status": "success", "tasks": []}

    from agent_core.core.registry.action import get_action_manager

    tasks = get_action_manager().background.tasks(input_data.get("_session_id"))
    return {"status": "success", "tasks": [task.snapshot() for task in tasks]}


@action(
    name="task_output",
    effects=[],
    description=(
        "Read a background task's output written since you last read it, "
        "with its state (and its result once it ended). block=true first "
        "waits for the task to end, at most timeout_seconds. You are notified "
        "when a task ends: do not call this in a loop to wait for one; end "
        "your turn instead."
    ),
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    input_schema={
        "task_id": {
            "type": "string",
            "required": True,
            "description": "The task's task_id.",
        },
        "block": {
            "type": "boolean",
            "required": False,
            "description": "Wait for the task to end before reading (default false).",
        },
        "timeout_seconds": {
            "type": "integer",
            "required": False,
            "description": "With block: the longest to wait, in seconds (default 60).",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "state": {"type": "string", "example": "running"},
        "output": {"type": "string", "description": "Output since the last read."},
        "result": {
            "type": "object",
            "description": "The task's result, once it ended.",
        },
    },
    test_payload={"task_id": "00000000", "simulated_mode": True},
    display_param="task_id",
    icon="ScrollText",
)
async def task_output(input_data: dict) -> dict:
    if input_data.get("simulated_mode"):
        return {"status": "success", "state": "completed", "output": ""}

    import asyncio

    from agent_core.core.impl.action.background import setting
    from agent_core.core.registry.action import get_action_manager

    task_id = str(input_data.get("task_id") or "").strip()
    task = get_action_manager().background.get(input_data.get("_session_id"), task_id)
    if task is None:
        return {
            "status": "error",
            "message": f"No background task '{task_id}' in this session; "
            "task_list shows them.",
        }
    if input_data.get("block") is True and task.running:
        timeout = input_data.get("timeout_seconds")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
        ):
            timeout = 60
        await task.wait(min(float(timeout), float(setting("wait_max_seconds"))))
    text, skipped = await asyncio.to_thread(
        task.read_new_output, int(setting("output_read_chars"))
    )
    result = {
        "status": "success",
        "task_id": task.id,
        "state": task.state,
        "runtime_seconds": round(task.runtime_seconds()),
        "output": text,
    }
    if skipped:
        result["note"] = (
            f"{skipped} earlier characters are not shown; the whole output is in "
            f"{task.output_path}."
        )
    if not task.running:
        result["result"] = task.result
    return result


@action(
    name="task_stop",
    effects=[],
    description=(
        "Stop a running background task (its processes are killed). Its "
        "action_end records what it produced until then."
    ),
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    input_schema={
        "task_id": {
            "type": "string",
            "required": True,
            "description": "The task's task_id.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "state": {"type": "string", "example": "stopped"},
    },
    test_payload={"task_id": "00000000", "simulated_mode": True},
    display_param="task_id",
    icon="StopCircle",
)
async def task_stop(input_data: dict) -> dict:
    if input_data.get("simulated_mode"):
        return {"status": "success", "state": "stopped"}

    from agent_core.core.impl.action.background import StopReason
    from agent_core.core.registry.action import get_action_manager

    tasks = get_action_manager().background
    task_id = str(input_data.get("task_id") or "").strip()
    task = tasks.get(input_data.get("_session_id"), task_id)
    if task is None:
        return {
            "status": "error",
            "message": f"No background task '{task_id}' in this session; "
            "task_list shows them.",
        }
    if not task.running:
        return {
            "status": "success",
            "task_id": task.id,
            "state": task.state,
            "message": f"Task {task.id} had already ended ({task.state}).",
        }
    await tasks.stop(task, StopReason.AGENT)
    return {"status": "success", "task_id": task.id, "state": task.state}


@action(
    name="task_message",
    effects=[],
    description=(
        "Send a message to a running background task: a sub-agent reads it as "
        "an instruction before its next step. Other tasks (shell commands "
        "among them) do not read messages, and sending them one is an error."
    ),
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    input_schema={
        "task_id": {
            "type": "string",
            "required": True,
            "description": "The task's task_id.",
        },
        "message": {
            "type": "string",
            "required": True,
            "description": "What to send.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
    },
    test_payload={"task_id": "00000000", "message": "status?", "simulated_mode": True},
    display_param="message",
    icon="MessageSquare",
)
def task_message(input_data: dict) -> dict:
    if input_data.get("simulated_mode"):
        return {"status": "success"}

    from agent_core.core.registry.action import get_action_manager

    task_id = str(input_data.get("task_id") or "").strip()
    message = str(input_data.get("message") or "").strip()
    task = get_action_manager().background.get(input_data.get("_session_id"), task_id)
    if task is None:
        return {
            "status": "error",
            "message": f"No background task '{task_id}' in this session; "
            "task_list shows them.",
        }
    if not message:
        return {"status": "error", "message": "message is required."}
    if task.child_session_id is None:
        # Only a sub-agent's task (it drives a session) reads its messages.
        return {
            "status": "error",
            "message": f"Task {task.id} does not read messages; only sub-agent "
            "tasks do.",
        }
    if not task.send(message):
        return {
            "status": "error",
            "message": f"Task {task.id} has already ended ({task.state}).",
        }
    return {"status": "success", "task_id": task.id}
