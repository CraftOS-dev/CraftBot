# -*- coding: utf-8 -*-
"""
Shared type definitions for state management.

This module contains types that are used by both CraftBot and CraftBot
state implementations.
"""

from dataclasses import dataclass
from typing import Any, Dict, NamedTuple


class AgentProperties:
    """
    Container for agent properties that persist across a task lifecycle.

    This class provides a flexible key-value store for agent properties.

    Attributes:
        current_task_id: ID of the currently active task
    """

    def __init__(self, current_task_id: str = ""):
        """
        Initialize AgentProperties.

        Args:
            current_task_id: ID of the current task (default: empty string)
        """
        self.current_task_id = current_task_id

    # ───────────────
    # Public API
    # ───────────────

    def set_property(self, key: str, value: Any) -> None:
        """
        Set or override an agent property.

        Args:
            key: Property name
            value: Property value
        """
        setattr(self, key, value)

    def get_property(self, key: str, default: Any = None) -> Any:
        """
        Safely read a property value.

        Args:
            key: Property name
            default: Default value if property doesn't exist

        Returns:
            Property value or default
        """
        return getattr(self, key, default)

    def to_dict(self) -> Dict[str, Any]:
        """
        Get external-safe snapshot of agent state.

        Returns:
            Dictionary containing all standard properties
        """
        return self._to_dict()

    # ───────────────
    # Internal helpers
    # ───────────────

    def _to_dict(self) -> Dict[str, Any]:
        """
        Internal: canonical source of agent state.

        Returns:
            Dictionary with core property values
        """
        return {
            "current_task_id": self.current_task_id,
        }


class ReasoningResult(NamedTuple):
    """
    Result of an agent reasoning step.

    Attributes:
        reasoning: The reasoning/thought process explanation
        action_query: The query/instruction for action selection
    """

    reasoning: str
    action_query: str


# ─────────────────────────────────────────────────────────────────────────────
# Two-Tier State Types
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class MainState:
    """Cross-session runtime state.

    Holds process-wide context that is not owned by any single session,
    such as the main event stream snapshot and the GUI flag.

    Attributes:
        main_event_stream: Snapshot of main event stream for context
        gui_mode: Whether running in GUI mode
    """

    main_event_stream: str = ""
    gui_mode: bool = False
