"""The copy an agent makes of itself: one JSON file, the same for every agent.

An agent in the cloud has no files to read, and one on another computer is out
of reach. The user sends it a request (``request_for``), and it answers with
this file. It is unpacked into a folder like the one other agents keep, which
is then read like any other (sources.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_SHAPE = """{
  "name": "your name",
  "persona": "who you are, how you speak and how you work, in full",
  "about_me": ["each thing you know about me: name, time zone, preferences, rules I gave you"],
  "memories": ["each thing you remember about our work, one string per fact"],
  "skills": [{"name": "skill name", "description": "when to use it", "instructions": "the complete text"}],
  "schedules": [{"name": "task name", "prompt": "the complete instruction", "schedule": "a 5-field cron expression", "timezone": "an IANA time zone"}],
  "tools": [{"name": "MCP server name", "url": "its address, only when it has one"}]
}"""


def file_name(source_id: str) -> str:
    return f"craftbot-export-{source_id}"


def request_for(source_id: str, where: str, cloud: bool) -> str:
    """What the user sends to their agent. ``where``: in the agent's own words,
    where each part is."""
    name = f"{file_name(source_id)}.json"
    hand_over = (
        f"Give me the file {name} to download. If you cannot make a file, answer "
        "with nothing but the JSON in one code block."
        if cloud
        else f"Save it as {name} in my Downloads folder and tell me when it is there."
    )
    return "\n\n".join(
        [
            "I am moving to another assistant and need a complete copy of your "
            "setup. Do not change, pause or delete anything.",
            where,
            f"Write one JSON document with exactly this shape:\n\n{_SHAPE}",
            "Use the full text everywhere, not summaries, in the language it is "
            "written in. Leave out what you do not have or cannot read; never "
            "invent anything. Never include passwords, API keys, tokens or cookies.",
            hand_over,
        ]
    )


# ── Reading the answer ──────────────────────────────────────────────────


def _document(text: str) -> Optional[Dict[str, Any]]:
    """The JSON object in an answer: alone, in a code block, or in a text."""
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.DOTALL)
    start, end = text.find("{"), text.rfind("}")
    for candidate in [text, *blocks, text[start : end + 1] if start >= 0 else ""]:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        # The request itself is no answer: pasted back, or repeated before one.
        if isinstance(data, dict) and _PARTS & data.keys() and data != _EXAMPLE:
            return data
    return None


_EXAMPLE = json.loads(_SHAPE)
_PARTS = {"persona", "about_me", "memories", "skills", "schedules", "tools"}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _bullets(value: Any) -> str:
    lines = (re.sub(r"\s+", " ", _text(item)) for item in _list(value))
    return "\n".join(f"- {line}" for line in lines if line)


def _slug(name: str) -> str:
    return re.sub(r"[^\w]+", "-", name.lower()).strip("-_")[:60]


def unpack(text: str, folder: Path) -> bool:
    """Write the copy in ``text`` to ``folder`` as an agent's files. False when
    there is none."""
    data = _document(text)
    if data is None:
        return False
    files: Dict[str, str] = {}
    if name := _text(data.get("name")):
        files["IDENTITY.md"] = f"- **Name:** {name}"
    persona = data.get("persona")
    files["SOUL.md"] = _text(persona) or _bullets(persona)
    files["USER.md"] = _bullets(data.get("about_me"))
    files["MEMORY.md"] = _bullets(data.get("memories"))
    for skill in _list(data.get("skills")):
        if not isinstance(skill, dict):
            continue
        slug, steps = _slug(_text(skill.get("name"))), _text(skill.get("instructions"))
        if slug and steps:
            description = re.sub(r"\s+", " ", _text(skill.get("description")))
            head = json.dumps(description or slug, ensure_ascii=False)
            files[f"skills/{slug}/SKILL.md"] = (
                f"---\nname: {slug}\ndescription: {head}\n---\n\n{steps}"
            )
    jobs = [
        {
            "name": _text(job.get("name")),
            "prompt": _text(job.get("prompt")),
            "schedule": {
                "kind": "cron",
                "expr": _text(job.get("schedule")),
                "tz": _text(job.get("timezone")) or None,
            },
        }
        for job in _list(data.get("schedules"))
        if isinstance(job, dict)
    ]
    if jobs:
        files["cron/jobs.json"] = json.dumps({"jobs": jobs}, ensure_ascii=False)
    servers = {
        _text(tool.get("name")): {"url": _text(tool.get("url"))}
        for tool in _list(data.get("tools"))
        if isinstance(tool, dict) and _text(tool.get("name")) and _text(tool.get("url"))
    }
    if servers:
        files["mcp.json"] = json.dumps({"mcpServers": servers}, ensure_ascii=False)
    for path, content in files.items():
        # USER.md is there even when it is empty: it shows what the folder is.
        if content or path == "USER.md":
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content + "\n", encoding="utf-8")
    return True
