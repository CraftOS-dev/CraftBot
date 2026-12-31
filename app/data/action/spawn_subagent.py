from agent_core import action

# Importing the sub-agent package triggers ``app.subagent.definitions`` to
# load, which populates the registry. We use the populated registry below
# to build the action's description and ``agent_type`` enum dynamically —
# adding a new sub-agent type then only requires editing
# ``app/subagent/definitions/<your_agent>.py``; this action file stays
# untouched.
#
# IMPORTANT: this action file follows the CraftBot convention that
# every top-level ``def`` is itself an ``@action``-decorated handler.
# Do NOT add a sibling top-level helper function here. The internal
# action executor (agent_core/core/impl/action/executor.py) exec()s the
# stored action source and picks the FIRST function it finds — a sibling
# helper would be picked instead of the real action. The description
# below is therefore built as an inline expression, not via a helper def.
from app.subagent import list_subagent_names, get_subagent_definition


@action(
    name="spawn_subagent",
    effects=[],
    description="\n".join(
        [
            "Spawn a sub-agent in an isolated context for ONE FOCUSED job; "
            "returns its `result`. `query` must be self-contained (sub-agent "
            "sees no parent context). PARALLELIZABLE: emit one spawn_subagent "
            "call PER FOCUSED OBJECTIVE in the SAME decision batch. "
            "A single sub-agent covering 2+ objectives returns shallow results. "
            "It runs while you continue: you are "
            "notified with its result, task_message sends it an instruction, "
            "task_stop stops it. Background tasks a sub-agent starts that "
            "still run when it ends keep running: you "
            "are notified with its result when it ends, and it continues "
            "(you are notified again) when one of them ends or you send it a "
            "message.",
            "",
            "CODE: make a small code edit yourself; delegate larger code work "
            "to coding_agent, one per independent part in the same batch.",
            "",
            "PARALLEL WRITERS: two sub-agents never write the same file at the "
            "same time.",
            "- Parts that can each own their files, in any folder: name in each "
            "query the files it owns, and give each shared file (entry page, "
            "config, package manifest) to one of them or keep it yourself. "
            "They work on the files in place and see each other's files. When "
            "they end, integrate their parts and check the whole.",
            "- Parts that must change the same files, in a git repository with "
            "a commit: each gets isolation='worktree' with repository=<a path "
            "in it>. It works in a git worktree of its own, on a new branch "
            "from the repository's HEAD (uncommitted changes, files git "
            "ignores and the other parts' changes are not in it), so none "
            "overwrites another's files or yours. A worktree left unchanged is "
            "removed; otherwise the result names its path and branch. Merge "
            "each branch into the repository yourself, resolve conflicts, "
            "check the merged code, then remove the worktree (git worktree "
            "remove) and the branch.",
            "- Parts that must change the same files anywhere else (no git "
            "repository, or a folder git ignores): run them one after another.",
            "",
            "Available agent_types:",
            *(
                f"- {name}: {get_subagent_definition(name).description}"
                for name in list_subagent_names()
            ),
        ]
    ),
    default=True,
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    irreversible=False,
    input_schema={
        "agent_type": {
            "type": "string",
            "required": True,
            # Enum built from the registry so new types are picked up
            # automatically. The per-type description above tells the
            # spawning agent how each one behaves.
            "enum": list_subagent_names(),
            "description": (
                "Which sub-agent type to spawn. See the per-type lines in "
                "this action's description for what each one does."
            ),
        },
        "query": {
            "type": "string",
            "required": True,
            "description": (
                "Fully self-contained instruction for the sub-agent. NO "
                "context from your task carries over — include every file "
                "path, URL, identifier, criterion, and output-shape "
                "requirement the sub-agent needs."
            ),
        },
        "isolation": {
            "type": "string",
            "required": False,
            "enum": ["worktree"],
            "description": (
                "'worktree': the sub-agent works in a git worktree of its own "
                "of `repository`, so parallel writers never overwrite each "
                "other. Omit to let it work on the files in place."
            ),
        },
        "repository": {
            "type": "string",
            "required": False,
            "description": (
                "With isolation='worktree': an absolute path inside the git "
                "repository the sub-agent works on."
            ),
        },
    },
    path_params=["repository"],
    output_schema={
        "status": {
            "type": "string",
            "description": (
                "Terminal status of the sub-agent: 'completed', 'failed', or 'error'."
            ),
        },
        "result": {
            "type": "string",
            "description": (
                "The sub-agent's final output. This is the only field you "
                "should act on — everything else is metadata. Shape depends "
                "on agent_type (see this action's description)."
            ),
        },
        "child_task_id": {
            "type": "string",
            "description": "The sub-agent's internal id (for logging only).",
        },
        "iterations": {
            "type": "integer",
            "description": "How many action turns the sub-agent ran.",
        },
        "agent_type": {
            "type": "string",
            "description": "Echo of the agent_type that was spawned.",
        },
        # NOTE: token usage is intentionally not surfaced here. The LLM
        # layer's task_attribution mechanism already rolls each sub-agent's
        # tokens up to the parent task at billing time, which is correct.
    },
    test_payload={
        "agent_type": "research_agent",
        "query": "What is the capital of France?",
        "simulated_mode": True,
    },
    background="always",
    icon="Bot",
)
async def spawn_subagent(input_data: dict) -> dict:
    # Imports inside the function — required by the action runtime model.
    from app.internal_action_interface import InternalActionInterface

    if input_data.get("simulated_mode"):
        return {
            "status": "completed",
            "result": "Simulated sub-agent result.",
            "child_task_id": "sub_test",
            "iterations": 0,
            "agent_type": input_data.get("agent_type", "research_agent"),
        }

    agent_type = (input_data.get("agent_type") or "").strip()
    query = (input_data.get("query") or "").strip()

    if not agent_type:
        return {"status": "error", "result": "", "message": "agent_type is required."}
    if not query:
        return {
            "status": "error",
            "result": "",
            "message": "query is required and must be self-contained.",
        }

    manager = InternalActionInterface.subagent_manager
    if manager is None:
        return {
            "status": "error",
            "result": "",
            "message": "Sub-agent runtime is not initialized. Check AgentBase bootstrap.",
        }

    # ActionManager injects _session_id: the spawning session's id.
    session_id = input_data.get("_session_id")
    isolation = (input_data.get("isolation") or "").strip() or None
    repository = (input_data.get("repository") or "").strip() or None
    if isolation and not repository:
        from app.session.project_folder import folder_of

        repository = folder_of(session_id)
    try:
        sub = manager.spawn(
            agent_type,
            query,
            parent_session_id=session_id,
            isolation=isolation,
            repository=repository,
        )
    except ValueError as e:
        return {"status": "error", "result": "", "message": str(e)}

    # As a background task, the chat shows the sub-agent's steps under it.
    from agent_core.core.impl.action.background import current_task

    task = current_task()
    if task is not None:
        task.link_session(sub.id)

    # An async action runs on the spawning turn's event loop, so stopping
    # that run (or the background task) cancels the sub-agent with it, and
    # kills the commands it is running.
    from agent_core.core.impl.action.cancellation import (
        link_child_session,
        unlink_child_session,
    )

    owner = task.kill_key if task is not None else input_data.get("_session_id")
    link_child_session(owner, sub.id)
    try:
        await manager.run(sub)
    finally:
        unlink_child_session(owner, sub.id)

    return {
        "status": sub.status,
        "result": sub.result or "",
        "child_task_id": sub.id,
        "iterations": sub.iterations,
        "agent_type": sub.agent_type,
    }
