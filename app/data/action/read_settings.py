from agent_core import action


def _mcp_servers(hide_secrets) -> list:
    """mcp_config.json's servers: env and header values show only whether
    they are set, and any other known secret is masked."""
    import json

    from app.config import APP_CONFIG_PATH

    try:
        servers = json.loads((APP_CONFIG_PATH / "mcp_config.json").read_text(encoding="utf-8"))
        servers = servers.get("mcp_servers") or []
    except (OSError, ValueError, AttributeError):
        return []
    shown = []
    for server in servers:
        if not isinstance(server, dict):
            continue
        entry = hide_secrets({"server": server})["server"]
        for key in ("env", "headers"):
            if isinstance(server.get(key), dict):
                entry[key] = {k: ("set" if v else "not set") for k, v in server[key].items()}
        shown.append(entry)
    return shown


@action(
    name="read_settings",
    effects=[],
    description=(
        "Read CraftBot's settings (models and providers per interface, "
        "endpoints, proactive, memory, GUI and other options) with every API "
        "key and credential hidden: each one shows only whether it is set. "
        "Use this to see which provider or model the user has configured, "
        "instead of reading settings.json directly. Optional `section` returns "
        "one top-level section, e.g. 'model'; 'mcp_servers' lists the MCP "
        "servers in mcp_config.json."
    ),
    mode="CLI",
    action_sets=["core"],
    input_schema={
        "section": {
            "type": "string",
            "required": False,
            "description": "One top-level section to return, e.g. 'model'. Omit for all.",
            "example": "model",
        },
    },
    output_schema={
        "status": {"type": "string", "description": "success or error"},
        "settings": {"type": "object", "description": "Settings, secrets hidden"},
        "message": {"type": "string", "description": "Error detail"},
    },
    test_payload={"section": "model", "simulated_mode": True},
    display_param="section",
    icon="Settings",
)
def read_settings(input_data: dict) -> dict:
    if input_data.get("simulated_mode"):
        return {"status": "success", "settings": {"model": {"llm_provider": "anthropic"}}}
    from app.config import get_settings
    from app.security.redact import hide_secrets

    settings = hide_secrets(get_settings(reload=True))
    section = (input_data.get("section") or "").strip()
    if section == "mcp_servers":
        # Only when asked for: the shipped config lists over a hundred
        # servers, which would make every read_settings call long.
        return {"status": "success", "settings": {"mcp_servers": _mcp_servers(hide_secrets)}}
    if section:
        if section not in settings:
            sections = ", ".join(sorted([*settings, "mcp_servers"]))
            return {
                "status": "error",
                "settings": {},
                "message": f"No settings section '{section}'. Sections: {sections}.",
            }
        settings = {section: settings[section]}
    return {"status": "success", "settings": settings}
