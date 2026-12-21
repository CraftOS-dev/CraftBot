# syntax=docker/dockerfile:1
#
# CraftBot as an AgentBeats purple agent (A2A server on :9009).
#
# Build the base CraftBot image from the repo root first, then this one:
#   docker build -t craftbot-base .
#   docker build -f agentbeats/Dockerfile --build-arg BASE_IMAGE=craftbot-base -t craftbot-agentbeats .
#   docker run -p 9009:9009 -e ANTHROPIC_API_KEY=... craftbot-agentbeats

ARG BASE_IMAGE=craftbot-base
FROM ${BASE_IMAGE}

LABEL org.opencontainers.image.source="https://github.com/CraftOS-dev/CraftBot" `
      org.opencontainers.image.description="CraftBot as an AgentBeats A2A purple agent"

USER 10001:10001

# /opt/venv is owned by the runtime user. a2a-sdk 0.3.x provides
# a2a.server.apps.A2AStarletteApplication, which server.py uses.
RUN pip install --no-cache-dir "a2a-sdk[http-server]>=0.3.20,<1.0"

COPY --chown=10001:10001 agentbeats /app/agentbeats

ENV TASK_TIMEOUT=1800 \
    CRAFTBOT_APP_DIR=/app

EXPOSE 9009
HEALTHCHECK --interval=30s --timeout=10s --start-period=300s --retries=5 \
    CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://localhost:9009/.well-known/agent-card.json', timeout=8)"]

ENTRYPOINT ["tini", "-g", "--", "python", "/app/agentbeats/entrypoint.py"]
CMD ["--host", "0.0.0.0", "--port", "9009"]
