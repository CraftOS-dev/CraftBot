# -*- coding: utf-8 -*-
"""
Action class definition for agent actions.

Actions are the atomic units of work that an agent can execute. They can be
either atomic (directly executable code) or divisible (containing sub-actions).
"""

import datetime
from enum import Enum
from typing import Optional, List, Dict, Any


class BackgroundMode(str, Enum):
    """Whether a call of an action may go on as a background task.

    ``never``: every call finishes inside its turn (the default).
    ``optional``: the model chooses per call (``run_in_background``); a call
    that does not ask goes on in the background once it outlasts its turn.
    """

    NEVER = "never"
    OPTIONAL = "optional"
    ALWAYS = "always"


# The inputs the runtime adds to the schema of a BackgroundMode.OPTIONAL
# action (ActionRegistry), and reads back from a call's parameters
# (ActionManager). One definition, so no action declares them itself.
RUN_IN_BACKGROUND_INPUT = "run_in_background"
WAIT_FOR_RESULT_INPUT = "wait_for_result"
BACKGROUND_INPUT_SCHEMA: Dict[str, Dict[str, Any]] = {
    RUN_IN_BACKGROUND_INPUT: {
        "type": "boolean",
        "required": False,
        "description": (
            "Run this call as a background task: it returns a task_id at once "
            "and keeps running while you continue. You are notified with its "
            "result when it finishes; do not poll. task_output reads its "
            "output so far, task_stop stops it."
        ),
    },
    WAIT_FOR_RESULT_INPUT: {
        "type": "boolean",
        "required": False,
        "description": (
            "Whether this run waits for the call while it is a background "
            "task (default true). When true and you end your turn while it is "
            "still running, the run waits and continues when you are "
            "notified. Set false for a process that keeps running, such as "
            "a dev server or a watcher."
        ),
    },
}


class Action:
    """
    Defines an action that the agent can execute.

    Actions can be atomic (directly executable) or hierarchical (contain sub-actions).
    They support platform-specific overrides for code and schemas, allowing the same
    logical action to have different implementations on Windows, Linux, or macOS.

    Attributes:
        name: Unique identifier for the action
        description: Human-readable summary of what the action does
        action_type: Either "atomic" or "divisible"
        code: Python code to execute for atomic actions
        mode: Optional UI context flag (e.g., "GUI" or "CLI")
        execution_mode: Either "sandboxed" or "direct"
        input_schema: Schema describing expected inputs
        output_schema: Schema describing expected outputs
        sub_actions: Child actions for divisible actions
        platforms: List of supported platforms
        platform_overrides: Platform-specific code/schema overrides
        requirements: List of pip packages required
        timeout: Maximum execution time in seconds
        parallelizable: Whether this action can run in parallel with others
        background: Whether a call may go on as a background task
            (``BackgroundMode`` value)
    """

    DEFAULT_TIMEOUT: int = (
        30000  # 500 minutes max timeout (GUI mode might need more time)
    )

    def __init__(
        self,
        name: str,
        description: str,
        action_type: str,
        code: Optional[str] = None,
        mode: Optional[str] = None,
        execution_mode: str = "sandboxed",
        input_schema: Optional[dict] = None,
        output_schema: Optional[dict] = None,
        sub_actions: Optional[List["Action"]] = None,
        last_use: bool = None,
        default: bool = False,
        platforms: List[str] = ["windows", "linux", "darwin"],
        platform_overrides: dict[str, dict] = {},
        requirements: Optional[List[str]] = None,
        timeout: Optional[int] = None,
        parallelizable: bool = True,
        irreversible: bool = False,
        integration: Optional[str] = None,
        effects: Optional[List[str]] = None,
        result_source: Optional[str] = None,
        recipient_param: Optional[str] = None,
        file_params: Optional[List[str]] = None,
        address_param: Optional[str] = None,
        path_params: Optional[List[str]] = None,
        folder_param: Optional[str] = None,
        path_separator: Optional[str] = None,
        background: str = BackgroundMode.NEVER.value,
        chain_group: Optional[str] = None,
    ):
        """
        Initialize a new Action definition.

        An action is the executable unit the agent can pick during routing. It can
        either be atomic (directly runnable code) or divisible (a set of
        sub-actions). Platform overrides can supply platform-specific code or
        schemas when the same logical action needs different implementations on
        Windows, Linux, or macOS.

        Args:
            name: Unique identifier for the action as referenced by routers and tasks.
            description: Human-readable summary of what the action does.
            action_type: Either "atomic" or "divisible" indicating how the
                action should be executed.
            code: Python code to execute for atomic actions; ignored when
                action_type is "divisible".
            mode: Optional UI context flag (e.g., "GUI" or "CLI") to control
                visibility.
            execution_mode: Either "sandboxed" (default) or "direct" for execution.
            input_schema: Schema describing expected inputs. Keys are parameter
                names; values include type, example, and description metadata.
            output_schema: Schema describing expected outputs in the same format as
                input_schema.
            sub_actions: Child actions to run when action_type is "divisible".
            last_use: Timestamp or marker for last usage, used for analytics.
            default: Whether this action should be offered as a default choice in
                routing flows.
            platforms: Platforms where the action is valid. Defaults to all
                supported operating systems.
            platform_overrides: Platform-specific overrides for code and schemas,
                keyed by lowercase platform name.
            requirements: List of pip package names required by this action.
                These will be auto-installed before execution if not already present.
            timeout: Maximum execution time in seconds. Defaults to 30000 (500 minutes).
                Actions exceeding this timeout will be terminated.
            parallelizable: Whether this action can be executed in parallel with others.
                Defaults to True. Set to False for write operations, GUI actions,
                state changes, send_message, etc.
            irreversible: Whether the action's side effect cannot be undone once
                it reaches the outside world (send email/message, post publicly).
                Irreversible actions are guarded by the activity ledger so a
                completed run is never silently re-executed after a crash.
            background: Whether a call may go on as a background task
                (``BackgroundMode`` value).
        """
        self.name = name
        self.description = description
        self.action_type = action_type
        self.code = code  # For atomic actions; if 'divisible', use sub_actions instead

        self.platforms: List[str] = platforms
        self.platform_overrides: dict[str, dict] = platform_overrides

        # Keep input/output_schema as plain dictionaries without "properties" or "required"
        self.input_schema = input_schema or {}
        self.output_schema = output_schema or {}

        self.sub_actions = sub_actions or []
        self.created_at = datetime.datetime.utcnow().isoformat()
        self.updated_at = self.created_at
        self.last_use = last_use
        self.default = default
        self.mode = mode
        self.execution_mode = execution_mode
        self.requirements = requirements or []
        self.timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.parallelizable = parallelizable
        self.irreversible = irreversible
        # Security declarations (see ActionMetadata): the integration the
        # action belongs to, what it can do, where its result comes from, and
        # for a text message, the input naming who receives it.
        self.integration = integration
        self.effects = list(effects) if effects is not None else None
        self.result_source = result_source
        self.recipient_param = recipient_param
        self.file_params = list(file_params) if file_params else None
        self.address_param = address_param
        # Its inputs that name local files and folders (see ActionMetadata):
        # in a chat with a project folder they start from it.
        self.path_params = list(path_params) if path_params else None
        self.folder_param = folder_param
        self.path_separator = path_separator
        self.background = BackgroundMode(background).value
        # Actions of one chain group may run in order in one turn (a chain).
        # Never for an irreversible action.
        self.chain_group = None if irreversible else chain_group

    @property
    def display_name(self) -> str:
        """
        Return a user-friendly display name from the snake_case name.

        Examples:
            'grep_files' -> 'Grep files'
            'mouse_click' -> 'Mouse click'
            'web_search' -> 'Web search'

        Returns:
            Human-readable display name
        """
        return self.name.replace("_", " ").capitalize()

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert Action to a dictionary format (for database storage).

        Returns:
            Dictionary representation of the action
        """
        return {
            "name": self.name,
            "description": self.description,
            "type": self.action_type,
            "code": self.code,
            "mode": self.mode,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "subActions": [sub_action.to_dict() for sub_action in self.sub_actions],
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "lastUse": self.last_use,
            "default": self.default,
            "platforms": self.platforms,
            "platform_overrides": self.platform_overrides,
            "execution_mode": self.execution_mode,
            "requirements": self.requirements,
            "timeout": self.timeout,
            "parallelizable": self.parallelizable,
            "irreversible": self.irreversible,
            "integration": self.integration,
            "effects": self.effects,
            "result_source": self.result_source,
            "recipient_param": self.recipient_param,
            "file_params": self.file_params,
            "address_param": self.address_param,
            "path_params": self.path_params,
            "folder_param": self.folder_param,
            "path_separator": self.path_separator,
            "background": self.background,
            "chain_group": self.chain_group,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Action":
        """
        Create an Action object from a dictionary (used when loading from DB).

        Args:
            data: Dictionary containing action data

        Returns:
            Action instance
        """
        sub_actions = [cls.from_dict(sub) for sub in data.get("subActions", [])]

        # Fallback logic for older fields if input_schema/output_schema not present
        input_schema = data.get("input_schema") or data.get("input") or {}
        output_schema = (
            data.get("output_schema")
            or data.get("expected_output")
            or data.get("expected_output_schema")
            or {}
        )

        data_to_return = cls(
            name=data["name"],
            description=data["description"],
            action_type=data["type"],
            code=data.get("code"),
            mode=data.get("mode", ""),
            input_schema=input_schema,
            output_schema=output_schema,
            sub_actions=sub_actions,
            default=data.get("default", False),
            platforms=data.get("platforms", ["windows", "linux", "darwin"]),
            platform_overrides=data.get("platform_overrides", {}),
            execution_mode=data.get("execution_mode", "sandboxed"),
            requirements=data.get("requirements", []),
            timeout=data.get("timeout"),
            parallelizable=data.get("parallelizable", True),
            irreversible=data.get("irreversible", False),
            integration=data.get("integration"),
            effects=data.get("effects"),
            result_source=data.get("result_source"),
            recipient_param=data.get("recipient_param"),
            file_params=data.get("file_params"),
            address_param=data.get("address_param"),
            path_params=data.get("path_params"),
            folder_param=data.get("folder_param"),
            path_separator=data.get("path_separator"),
            background=data.get("background", BackgroundMode.NEVER.value),
            chain_group=data.get("chain_group"),
        )

        return data_to_return
