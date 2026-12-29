"""General settings management for UI layer.

Provides functions for managing general application settings that can be
used by any interface adapter (Browser, CLI).
"""

from typing import Dict, Any, Optional
import re
import shutil

from app.config import AGENT_FILE_SYSTEM_PATH, AGENT_FILE_SYSTEM_TEMPLATE_PATH


# ─────────────────────────────────────────────────────────────────────
# Agent File Operations
# ─────────────────────────────────────────────────────────────────────


def read_agent_file(filename: str) -> Dict[str, Any]:
    """Read an agent file (USER.md, AGENT.md, etc.).

    Args:
        filename: The filename to read (e.g., "USER.md", "AGENT.md")

    Returns:
        Dict with 'success', 'content' or 'error' fields
    """
    # Validate filename to prevent directory traversal
    allowed_files = {
        "USER.md",
        "AGENT.md",
        "SOUL.md",
        "ROLE.md",
        "MEMORY.md",
        "PROACTIVE.md",
    }
    if filename not in allowed_files:
        return {
            "success": False,
            "error": f"Invalid filename. Allowed files: {', '.join(allowed_files)}",
        }

    file_path = AGENT_FILE_SYSTEM_PATH / filename

    try:
        if not file_path.exists():
            # Try to copy from template
            template_path = AGENT_FILE_SYSTEM_TEMPLATE_PATH / filename
            if template_path.exists():
                shutil.copy(template_path, file_path)
            else:
                return {"success": False, "error": f"File not found: {filename}"}

        content = file_path.read_text(encoding="utf-8")
        return {"success": True, "content": content}
    except Exception as e:
        return {"success": False, "error": f"Failed to read {filename}: {str(e)}"}


def write_agent_file(filename: str, content: str) -> Dict[str, Any]:
    """Write content to an agent file.

    Args:
        filename: The filename to write (e.g., "USER.md", "AGENT.md")
        content: The content to write

    Returns:
        Dict with 'success' and optional 'error' fields
    """
    # Validate filename to prevent directory traversal
    allowed_files = {"USER.md", "AGENT.md", "SOUL.md", "ROLE.md"}
    if filename not in allowed_files:
        return {
            "success": False,
            "error": f"Invalid filename for writing. Allowed files: {', '.join(allowed_files)}",
        }

    file_path = AGENT_FILE_SYSTEM_PATH / filename

    try:
        # Ensure directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)

        file_path.write_text(content, encoding="utf-8")
        from app.security.memory_guard import record_owner_write

        record_owner_write(file_path, whole_file=True)
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": f"Failed to write {filename}: {str(e)}"}


def restore_agent_file(filename: str) -> Dict[str, Any]:
    """Restore an agent file from its template.

    Args:
        filename: The filename to restore (e.g., "USER.md", "AGENT.md")

    Returns:
        Dict with 'success', 'content' or 'error' fields
    """
    # Validate filename
    allowed_files = {
        "USER.md",
        "AGENT.md",
        "SOUL.md",
        "ROLE.md",
        "PROACTIVE.md",
    }
    if filename not in allowed_files:
        return {
            "success": False,
            "error": f"Invalid filename for restore. Allowed files: {', '.join(allowed_files)}",
        }

    template_path = AGENT_FILE_SYSTEM_TEMPLATE_PATH / filename
    target_path = AGENT_FILE_SYSTEM_PATH / filename

    try:
        if not template_path.exists():
            return {"success": False, "error": f"Template not found for: {filename}"}

        # Copy template to target
        shutil.copy(template_path, target_path)
        from app.security.memory_guard import record_owner_write

        record_owner_write(target_path, whole_file=True)

        # Read and return the restored content
        content = target_path.read_text(encoding="utf-8")
        return {"success": True, "content": content}
    except Exception as e:
        return {"success": False, "error": f"Failed to restore {filename}: {str(e)}"}


# ─────────────────────────────────────────────────────────────────────
# Reset Operations
# ─────────────────────────────────────────────────────────────────────


async def reset_agent_state(controller, components=None) -> Dict[str, Any]:
    """Reset the agent state.

    With ``components=None`` this is a full reset (equivalent to /reset). When
    ``components`` is a list of component names (see
    ``AgentBase.RESET_COMPONENTS``), only those parts are reset — this backs the
    settings "Reset Agent" checklist.

    Args:
        controller: The UIController instance
        components: Optional list of component names to reset selectively.

    Returns:
        Dict with 'success' and optional 'error'/'message' fields
    """
    try:
        # Reset UI state
        controller.state_store.reset()

        # Reset agent state (full or selective)
        message = await controller.agent.reset_agent_state(components=components)

        return {"success": True, "message": message or "Agent state has been reset."}
    except Exception as e:
        return {"success": False, "error": f"Failed to reset agent state: {str(e)}"}


# ─────────────────────────────────────────────────────────────────────
# Settings Persistence
# ─────────────────────────────────────────────────────────────────────


_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def _mascot_colors(value: Any) -> Optional[Dict[str, str]]:
    """The two colors of the CraftBot mascot from a request; None for the
    original ones."""
    if value is None:
        return None
    colors = {
        part: value.get(part) if isinstance(value, dict) else None
        for part in ("body", "accent")
    }
    if not all(isinstance(c, str) and _COLOR.fullmatch(c) for c in colors.values()):
        raise ValueError("The mascot has a body and an accent color, as #RRGGBB.")
    return colors


def get_general_settings() -> Dict[str, Any]:
    """Get general application settings.

    Returns:
        Dict containing current settings
    """
    from app.onboarding import onboarding_manager
    from app.config import get_keep_awake, get_ui_language

    return {
        "agent_name": onboarding_manager.state.agent_name or "Agent",
        "mascot_colors": onboarding_manager.state.mascot_colors,
        "language": get_ui_language(),
        "keep_awake": get_keep_awake(),
        # Theme is handled client-side (stored in localStorage)
        # Add more settings here as needed
    }


def update_general_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Update general application settings.

    Args:
        settings: Dict of settings to update

    Returns:
        Dict with 'success' and optional 'error' fields
    """
    from app.onboarding import onboarding_manager
    from app.config import (
        set_desktop_mascot_settings,
        set_keep_awake,
        set_ui_language,
    )

    try:
        if "agent_name" in settings:
            onboarding_manager.state.agent_name = settings["agent_name"]
            onboarding_manager.save()

        if "mascot_colors" in settings:
            colors = _mascot_colors(settings["mascot_colors"])
            onboarding_manager.state.mascot_colors = colors
            onboarding_manager.save()

        if "desktop_mascot" in settings:
            set_desktop_mascot_settings(settings["desktop_mascot"])

        if "language" in settings:
            set_ui_language(settings["language"])

        if "keep_awake" in settings:
            set_keep_awake(settings["keep_awake"])

        return {"success": True}
    except Exception as e:
        return {"success": False, "error": f"Failed to update settings: {str(e)}"}
