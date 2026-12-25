"""How the app runs the agent for one Task: in Docker for real, in-process in tests and dev.

Both take the same `TaskRequest` (with the Task's gateway key) and yield the lines the agent
wrote, which the app reads as untrusted (`qbot.tasks.events`). In-process, the agent calls the
gateway's ASGI app with no socket, through the same checks as in Docker.

**The fake-model e2e seam:** `InProcessAgentRunner(gateway, model)` where `model` builds a chat
model for each request, e.g. `qbot.agent.fake_model.demo_model()`, or your own
`lambda request: scripted(AIMessage(tool_calls=[...]), "answer")` to drive a gateway tool.
`tests/e2e_app.py` wires one; `make dev` uses `QBOT_AGENT=fake`. `through_gateway(gateway)` is
the real thing in-process: the agent's own Claude or Ollama client, reaching the gateway's app with
no socket, so the gateway's model calls, metering and budget apply (point the gateway at fakes).
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable
from typing import Protocol, runtime_checkable

import anthropic
import httpx
import httpx2
from langchain_core.language_models import BaseChatModel

from qbot.agent.fake_model import demo_model
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.model import AgentModels, gateway_models
from qbot.agent.protocol import AgentEvent, TaskRequest
from qbot.agent.run import run_task
from qbot.gateway import Gateway

# One model for the whole Task, or the agent's and its Subagents'.
ModelFactory = Callable[[TaskRequest], BaseChatModel | AgentModels]

log = logging.getLogger("qbot.tasks")


# Where the in-process agent seems to call from: loopback, as the relay's calls arrive.
IN_PROCESS_CLIENT = ("127.0.0.1", 50000)


def through_gateway(gateway: Gateway) -> Callable[[TaskRequest], AgentModels]:
    """The agent's real model clients for each Task (Claude or Ollama, as the Task's models say),
    calling `gateway`'s app in-process through every check the gateway makes."""

    def models(request: TaskRequest) -> AgentModels:
        claude = anthropic.DefaultAsyncHttpxClient(
            transport=httpx2.ASGITransport(app=gateway.app, client=IN_PROCESS_CLIENT)
        )
        ollama = httpx.ASGITransport(app=gateway.app, client=IN_PROCESS_CLIENT)
        return gateway_models(request, anthropic_client=claude, ollama_transport=ollama)

    return models


class AgentUnavailable(Exception):
    """The agent can't start (Docker isn't running, its image is missing or stale…). The message
    is the Owner's words, and says what to do."""


class AgentRunner(Protocol):
    def run(self, request: TaskRequest) -> AsyncIterator[str]:
        """The agent's stdout lines for `request`, until it exits. Raises `AgentUnavailable` if
        the agent can't start; the Task then waits in the queue (`qbot.tasks.service`)."""
        ...


@runtime_checkable
class PreparedRunner(Protocol):
    """A runner that can say, without running a Task, whether the agent could start now (Docker
    running, the image current…). While the agent is down the app asks it until it can; a runner
    without it is taken as always able to."""

    async def prepare(self) -> None:
        """Returns if the agent can start; if not, raises `AgentUnavailable` saying why."""
        ...


@runtime_checkable
class StartedRunner(Protocol):
    """A runner that keeps something ready while the app serves (a container for the next Task)."""

    def start(self) -> None: ...

    async def aclose(self) -> None: ...


class InProcessAgentRunner:
    def __init__(self, gateway: Gateway, model: ModelFactory) -> None:
        self._gateway = gateway
        self._model = model

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        lines: asyncio.Queue[str | None] = asyncio.Queue()

        async def emit(event: AgentEvent) -> None:
            await lines.put(event.model_dump_json())

        async def agent() -> None:
            transport = httpx.ASGITransport(app=self._gateway.app, client=IN_PROCESS_CLIENT)
            client = GatewayClient(request.key, transport=transport)
            try:
                made = self._model(request)
                models = made if isinstance(made, AgentModels) else AgentModels(made)
                await run_task(
                    request,
                    gateway=client,
                    model=models.main,
                    subagent_model=models.subagent,
                    emit=emit,
                )
            except Exception:
                # As a container that dies: no more lines, and the app resumes the Task.
                log.exception("Task %s: the in-process agent stopped", request.task_id)
            finally:
                await client.aclose()
                await lines.put(None)

        job = asyncio.create_task(agent())
        try:
            while (line := await lines.get()) is not None:
                yield line
        finally:
            if not job.done():
                job.cancel()


def runner_from_env(gateway: Gateway, gateway_port: int) -> AgentRunner:
    """The service's runner: Docker. `QBOT_AGENT=fake` (`make dev`) runs the demo fake model
    in-process instead."""
    if os.environ.get("QBOT_AGENT") == "fake":
        return InProcessAgentRunner(gateway, demo_model(delay=0.6))
    from qbot.container.docker import DockerAgentRunner

    return DockerAgentRunner(gateway_port=gateway_port, keep_spare=True)
