"""TestClients that talk to the app as the Owner's browser does: from 127.0.0.1, at localhost."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncBaseTransport

from qbot.agent.fake_model import demo_model
from qbot.app import create_app
from qbot.browser.driver import BrowserDriver
from qbot.gateway import Gateway
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.gateway.tools import ToolRegistry
from qbot.hearing.hearing import Ears
from qbot.mcp.service import McpNetwork
from qbot.secret_store import SecretStore
from qbot.settings import Settings
from qbot.slack.socket_mode import Connect
from qbot.tasks.runner import AgentRunner, InProcessAgentRunner
from qbot.telegram.api import BotApi
from support.authenticator import SoftAuthenticator
from support.fake_anthropic import FakeAnthropic
from support.fake_browser import FakeBrowser
from support.fake_github import FakeGitHub
from support.fake_hearing import FakeHearing
from support.fake_railway import FakeRailway
from support.fake_slack import FakeSocketMode
from support.fake_slack import web_transport as slack_web_transport
from support.fakes import MemorySecretStore


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, by: timedelta) -> None:
        self.now += by


@contextmanager
def local_client(
    settings: Settings,
    *,
    secret_store: SecretStore | None = None,
    clock: FakeClock | None = None,
    client_host: str = "127.0.0.1",
    agent_runner: Callable[[Gateway], AgentRunner] | None = None,
    gateway_tools: ToolRegistry | None = None,
    anthropic: AnthropicUpstream | None = None,
    ollama_transport: AsyncBaseTransport | None = None,
    mcp_network: McpNetwork | None = None,
    github_transport: AsyncBaseTransport | None = None,
    slack_transport: AsyncBaseTransport | None = None,
    slack_connect: Connect | None = None,
    telegram_api: BotApi | None = None,
    browser: BrowserDriver | None = None,
    hearing: Ears | None = None,
    railways_transport: AsyncBaseTransport | None = None,
    **kwargs: Any,
) -> Generator[TestClient]:
    """The app, with the agent in-process on the demo fake model unless `agent_runner` says
    otherwise, and a fake Anthropic, GitHub and railway unless `anthropic`, `github_transport` and
    `railways_transport` say otherwise: a test never reaches Docker, a real model, GitHub or the
    railway (the app's own routing question to Claude included)."""
    app = create_app(
        settings,
        secret_store=secret_store if secret_store is not None else MemorySecretStore(),
        clock=clock if clock is not None else FakeClock(),
        agent_runner=agent_runner or (lambda gateway: InProcessAgentRunner(gateway, demo_model())),
        gateway_tools=gateway_tools,
        anthropic=anthropic
        if anthropic is not None
        else AnthropicUpstream(transport=ASGITransport(FakeAnthropic().app)),
        ollama_transport=ollama_transport,
        mcp_network=mcp_network,
        github_transport=github_transport
        if github_transport is not None
        else FakeGitHub().transport(),
        slack_transport=slack_transport if slack_transport is not None else slack_web_transport(),
        slack_connect=slack_connect if slack_connect is not None else FakeSocketMode().connect,
        telegram_api=telegram_api,
        browser=browser if browser is not None else FakeBrowser(),
        hearing=hearing if hearing is not None else FakeHearing(),
        railways_transport=railways_transport
        if railways_transport is not None
        else FakeRailway().transport(),
    )
    with TestClient(app, base_url=settings.origin, client=(client_host, 50123), **kwargs) as client:
        yield client


def register_owner(client: TestClient, authenticator: SoftAuthenticator) -> str:
    """Registers the authenticator's passkey as the Owner's. Returns the recovery code."""
    options = client.post("/api/auth/register/options").json()
    response = client.post("/api/auth/register", json=authenticator.create(options))
    assert response.status_code == 200, response.text
    return response.json()["recoveryCode"]


def sign_in(client: TestClient, authenticator: SoftAuthenticator) -> None:
    options = client.post("/api/auth/sign-in/options").json()
    response = client.post("/api/auth/sign-in", json=authenticator.get(options))
    assert response.status_code == 204, response.text
