#!/usr/bin/env python3
"""Container entrypoint for the AgentBeats purple agent.

1. Seed a fresh CraftBot state dir: LLM provider + API key from env vars, and
   mark onboarding done so no wizard blocks a headless run.
2. Start CraftBot (browser edition backend, no UI needed) via docker/entrypoint.py.
3. Wait until CraftBot reports ready.
4. Run the A2A server (agentbeats/server.py) in the foreground.

Env vars:
  ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY (or GOOGLE_API_KEY) /
  OPENROUTER_API_KEY   key for the chosen provider
  CRAFTBOT_LLM_PROVIDER  default: anthropic
  CRAFTBOT_LLM_MODEL     default: the provider's default model
  TASK_TIMEOUT           seconds per A2A task (default 1800)
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

APP = Path(os.environ.get("CRAFTBOT_APP_DIR", "/app"))
STATE = Path(os.environ.get("CRAFTBOT_HOME") or "/data")
BACKEND_PORT = int(os.environ.get("CRAFTBOT_BACKEND_PORT", "7926"))

# provider -> (settings api_keys slot, env vars to read, in order)
KEY_ENV = {
    "anthropic": ("anthropic", ("ANTHROPIC_API_KEY",)),
    "openai": ("openai", ("OPENAI_API_KEY",)),
    "gemini": ("google", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "google": ("google", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "openrouter": ("openrouter", ("OPENROUTER_API_KEY",)),
}


def seed_settings() -> None:
    cfg_dir = STATE / "app" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / "settings.json"
    if path.exists():
        base = path
    else:
        base = APP / "app" / "config" / "settings.default.json"
    settings = json.loads(base.read_text(encoding="utf-8"))

    provider = os.environ.get("CRAFTBOT_LLM_PROVIDER", "anthropic").strip().lower()
    model = os.environ.get("CRAFTBOT_LLM_MODEL", "").strip() or None
    slot, envs = KEY_ENV.get(provider, (provider, (provider.upper() + "_API_KEY",)))
    key = next((os.environ[e] for e in envs if os.environ.get(e)), "")
    if not key:
        print(
            f"WARNING: no API key found in {', '.join(envs)}; the agent will not "
            "be able to call its LLM.",
            file=sys.stderr,
            flush=True,
        )

    block = settings.setdefault("model", {})
    block["llm_provider"] = provider
    block["vlm_provider"] = provider
    if model:
        block["llm_model"] = model
        block["vlm_model"] = model
    settings.setdefault("api_keys", {})[slot] = key
    # Headless: no interactive Mini Browser window, no drive-wide file crawl.
    settings.setdefault("mini_browser", {})["headless"] = True
    settings.setdefault("file_index", {})["prewarm_all_drives"] = False
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass

    now = datetime.now(timezone.utc).isoformat()
    (cfg_dir / "onboarding_config.json").write_text(
        json.dumps(
            {
                "hard_completed": True,
                "soft_completed": True,
                "hard_completed_at": now,
                "soft_completed_at": now,
                "user_name": "Benchmark",
                "agent_name": "CraftBot",
                "agent_profile_picture": None,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def wait_ready(proc: subprocess.Popen, timeout: float = 900) -> bool:
    ready_file = STATE / ".agent-ready"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://127.0.0.1:{BACKEND_PORT}/api/session-token"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            print(f"CraftBot exited early with code {proc.returncode}", file=sys.stderr)
            return False
        if ready_file.exists():
            try:
                opener.open(url, timeout=5).read()
                return True
            except Exception:  # noqa: BLE001
                pass
        time.sleep(2)
    print("Timed out waiting for CraftBot to become ready", file=sys.stderr)
    return False


def main() -> int:
    seed_settings()
    craftbot = subprocess.Popen(
        [sys.executable, str(APP / "docker" / "entrypoint.py")],
        cwd=str(APP),
        stdin=subprocess.DEVNULL,
    )
    server = None

    def shutdown(*_):
        for p in (server, craftbot):
            if p and p.poll() is None:
                p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    if not wait_ready(craftbot):
        shutdown()
        return 1
    print("CraftBot is ready; starting the A2A server", flush=True)
    server = subprocess.Popen(
        [sys.executable, str(APP / "agentbeats" / "server.py"), *sys.argv[1:]],
        cwd=str(APP / "agentbeats"),
    )
    while True:
        if server.poll() is not None:
            craftbot.terminate()
            return server.returncode or 0
        if craftbot.poll() is not None:
            server.terminate()
            return craftbot.returncode or 1
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
