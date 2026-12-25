"""The gateway as tests reach it: as the agent does, at qbot-gateway, from loopback."""

from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient

from qbot.agent.protocol import GATEWAY_URL, ModelChoice
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.gateway.grants import Grant
from qbot.gateway.tools import ToolRegistry
from qbot.model.ollama import Ollama
from qbot.settings import Settings
from support.clients import FakeClock
from support.fakes import MemorySecretStore

MODEL = ModelChoice(provider="anthropic", name="claude-sonnet-5-6")


def make_gateway(
    settings: Settings,
    secret_store: MemorySecretStore,
    *,
    tools: ToolRegistry | None = None,
    upstream: Callable[[httpx.Request], httpx.Response] | None = None,
    ollama: httpx.AsyncBaseTransport | None = None,
) -> Gateway:
    database = Database(settings.db_path)
    database.migrate()
    handler: Callable[[httpx.Request], httpx.Response] = upstream or (lambda _: httpx.Response(500))
    return Gateway(
        database=database,
        secret_store=secret_store,
        clock=FakeClock(),
        tools=tools or ToolRegistry(),
        anthropic=AnthropicUpstream(transport=httpx.MockTransport(handler)),
        ollama=Ollama(ollama),
    )


def agent_client(gateway: Gateway, grant: Grant | None, **headers: str) -> TestClient:
    """A client as the agent is: at qbot-gateway, from loopback, carrying `grant`'s key."""
    all_headers = {"authorization": f"Bearer {grant.key}"} if grant is not None else {}
    all_headers.update(headers)
    return TestClient(
        gateway.app, base_url=GATEWAY_URL, client=("127.0.0.1", 40000), headers=all_headers
    )


def open_task(gateway: Gateway, task_id: str = "task-1") -> Grant:
    return gateway.open(task_id, f"thread-{task_id}", MODEL)
