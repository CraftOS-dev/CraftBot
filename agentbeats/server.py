"""A2A server that exposes a headless CraftBot as an AgentBeats purple agent."""

from __future__ import annotations

import argparse
import os

import uvicorn
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.apps import A2AStarletteApplication
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentSkill,
    InvalidRequestError,
    Part,
    TaskState,
    TextPart,
    UnsupportedOperationError,
)
from a2a.utils import get_message_text, new_agent_text_message, new_task
from a2a.utils.errors import ServerError

from craftbot_client import CraftBotClient

TERMINAL_STATES = {
    TaskState.completed,
    TaskState.canceled,
    TaskState.failed,
    TaskState.rejected,
}

PREAMBLE = (
    "You are being evaluated by an automated benchmark. Nobody can answer "
    "questions while you work, so do not ask any. Complete the task fully on "
    "your own, using your tools as needed. Your last message must contain the "
    "final answer exactly in the format the task asks for.\n\n"
    "TASK:\n"
)


class Executor(AgentExecutor):
    def __init__(self, craftbot_port: int, task_timeout: float) -> None:
        self.client = CraftBotClient(port=craftbot_port)
        self.task_timeout = task_timeout
        self.sessions: dict[str, str] = {}  # A2A context_id -> CraftBot session id

    async def _ensure_connected(self) -> None:
        if not self.client.connected:
            await self.client.connect()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        msg = context.message
        if not msg:
            raise ServerError(error=InvalidRequestError(message="Missing message"))
        task = context.current_task
        if task and task.status.state in TERMINAL_STATES:
            raise ServerError(
                error=InvalidRequestError(message=f"Task {task.id} already processed")
            )
        if not task:
            task = new_task(msg)
            await event_queue.enqueue_event(task)

        context_id = task.context_id
        updater = TaskUpdater(event_queue, task.id, context_id)
        await updater.start_work()
        try:
            await self._ensure_connected()
            prior = self.sessions.get(context_id)
            prompt = get_message_text(msg)
            if prior is None:
                prompt = PREAMBLE + prompt

            async def progress(text: str) -> None:
                await updater.update_status(
                    TaskState.working,
                    new_agent_text_message(
                        text[:500], context_id=context_id, task_id=task.id
                    ),
                )

            sid, answer = await self.client.ask(
                prompt,
                session_id=prior,
                timeout=self.task_timeout,
                on_progress=progress,
            )
            if sid:
                self.sessions[context_id] = sid
            await updater.add_artifact(
                parts=[Part(root=TextPart(text=answer or "(no answer produced)"))],
                name="Answer",
            )
            await updater.complete()
        except Exception as e:  # noqa: BLE001
            print(f"Task failed: {e!r}", flush=True)
            await updater.failed(
                new_agent_text_message(
                    f"Agent error: {e}", context_id=context_id, task_id=task.id
                )
            )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise ServerError(error=UnsupportedOperationError())


def main() -> None:
    parser = argparse.ArgumentParser(description="CraftBot A2A purple agent")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9009)
    parser.add_argument("--card-url", help="URL to advertise in the agent card")
    parser.add_argument(
        "--craftbot-port", type=int, default=int(os.environ.get("CRAFTBOT_BACKEND_PORT", "7926"))
    )
    parser.add_argument(
        "--task-timeout", type=float, default=float(os.environ.get("TASK_TIMEOUT", "1800"))
    )
    args = parser.parse_args()

    skill = AgentSkill(
        id="general-agent",
        name="General computer-use agent",
        description=(
            "CraftBot by CraftOS: runs shell commands, browses the web, reads and "
            "writes files and documents, and uses tools to complete tasks autonomously."
        ),
        tags=["general", "agent", "tools", "browser", "shell"],
        examples=["Research a topic and write a report", "Fix a failing test in a repo"],
    )
    card = AgentCard(
        name="CraftBot",
        description="CraftBot (CraftOS): a general-purpose autonomous AI agent.",
        url=args.card_url or f"http://{args.host}:{args.port}/",
        version="1.0.0",
        default_input_modes=["text"],
        default_output_modes=["text"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[skill],
    )
    handler = DefaultRequestHandler(
        agent_executor=Executor(args.craftbot_port, args.task_timeout),
        task_store=InMemoryTaskStore(),
    )
    app = A2AStarletteApplication(agent_card=card, http_handler=handler)
    uvicorn.run(app.build(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
