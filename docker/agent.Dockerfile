# syntax=docker/dockerfile:1
# qbot's agent image (ADR-0001): `make agent-image` builds it from the repo root and labels it with
# the hash of the agent code it holds (qbot.container.code_hash), so the app refuses a stale one.
#
# What goes in: Python, the locked runtime dependencies, and `qbot.agent` (with the package's
# __init__). Nothing else of the app: no gateway, no secret store, no database code, no UI, no
# data, no env file, no key. docker/agent.Dockerfile.dockerignore keeps the rest of the repo out of
# the build. The app runs it locked down (qbot.container.spec): this non-root user, a read-only
# root, no capabilities, no new privileges, no mounts, no env, on an internal network.

ARG PYTHON_VERSION=3.14.6

# --- Build: the runtime dependencies, exactly as uv.lock pins them ---
FROM ghcr.io/astral-sh/uv:0.12.13 AS uv
FROM python:${PYTHON_VERSION}-slim-trixie AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY pyproject.toml uv.lock .python-version ./
# No dev dependencies, and not the project itself: only its code below is copied in.
RUN uv sync --locked --no-dev --no-install-project

# --- The image ---
FROM python:${PYTHON_VERSION}-slim-trixie

# No setuid or setgid binaries: nothing in the container needs one, and the build fails if one is left.
RUN find / -xdev -perm /6000 -type f -exec chmod a-s {} + \
  && test -z "$(find / -xdev -perm /6000 -type f)"
RUN groupadd --gid 10001 agent \
  && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin agent

COPY --from=dependencies /app/.venv /app/.venv
COPY src/qbot/__init__.py /app/src/qbot/__init__.py
COPY src/qbot/agent /app/src/qbot/agent

ENV PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin PYTHONPATH=/app/src
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp

USER 10001:10001
WORKDIR /tmp
# The app gives the command itself (qbot.container.spec); the relay runs `python -m
# qbot.agent.relay` in this same image.
CMD ["python", "-m", "qbot.agent"]
