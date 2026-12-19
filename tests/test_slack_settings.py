"""Settings → Slack: connecting qbot's own Slack app with its two tokens (kept in the Keychain,
never sent back), claiming it, and the app running over Socket Mode. Slack is a fake: its Web API
is an httpx transport and Socket Mode a fake WebSocket."""

import json
import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.settings import Settings
from qbot.slack.connection import MANIFEST
from qbot.slack.service import SlackService
from qbot.tasks.runner import InProcessAgentRunner
from support.agents import TalkingModels
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_slack import (
    APP_TOKEN,
    BOT_TOKEN,
    OWNER,
    FakeSlack,
    FakeSocketMode,
    dm,
    web_transport,
)
from support.fakes import MemorySecretStore

TOKENS = {"botToken": BOT_TOKEN, "appToken": APP_TOKEN}


def _service(client: TestClient) -> SlackService:
    app = client.app
    assert isinstance(app, FastAPI)
    return app.state.slack


def until(check: Callable[[], Any], what: str) -> Any:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {what}")


class Slack:
    """The fake Slack the app talks to: its Web API, its messages and its Socket Mode end."""

    def __init__(self, *, bot: str = "ok", app: str = "ok") -> None:
        self.messages = FakeSlack()
        self.calls: list[tuple[str, str]] = []
        self.transport = web_transport(bot=bot, app=app, calls=self.calls, slack=self.messages)
        self.socket = FakeSocketMode()


@pytest.fixture
def secrets() -> MemorySecretStore:
    return MemorySecretStore()


@pytest.fixture
def slack() -> Slack:
    return Slack()


@pytest.fixture
def app_client(
    settings: Settings,
    clock: FakeClock,
    secrets: MemorySecretStore,
    slack: Slack,
    authenticator: SoftAuthenticator,
) -> Iterator[TestClient]:
    models = TalkingModels()
    with local_client(
        settings,
        clock=clock,
        secret_store=secrets,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, models),
        slack_transport=slack.transport,
        slack_connect=slack.socket.connect,
    ) as client:
        register_owner(client, authenticator)
        yield client


def test_before_it_is_set_up_slack_is_off_with_the_manifest_to_paste(
    app_client: TestClient,
) -> None:
    view = app_client.get("/api/slack").json()
    assert view["state"] == "off"
    assert view["owner"] is None
    assert json.loads(view["manifest"]) == MANIFEST
    new_app_url: str = view["newAppUrl"]
    query = parse_qs(urlparse(new_app_url).query)
    assert json.loads(query["manifest_json"][0]) == MANIFEST
    assert MANIFEST["settings"]["socket_mode_enabled"] is True
    assert MANIFEST["display_information"]["name"] == "qbot"


def test_connecting_keeps_the_tokens_in_the_keychain_and_never_sends_them_back(
    app_client: TestClient, secrets: MemorySecretStore, slack: Slack
) -> None:
    response = app_client.put("/api/slack/tokens", json=TOKENS)
    assert response.status_code == 200, response.text
    assert BOT_TOKEN not in response.text
    assert APP_TOKEN not in response.text
    assert secrets.values == {"slack-bot-token": BOT_TOKEN, "slack-app-token": APP_TOKEN}
    names = [s["name"] for s in app_client.get("/api/secrets").json()]
    assert {"slack-bot-token", "slack-app-token"} <= set(names)
    until(lambda: app_client.get("/api/slack").json()["state"] == "connected", "connected")
    view = app_client.get("/api/slack").json()
    assert (view["workspace"], view["bot"]) == ("Kobi's", "qbot")
    assert BOT_TOKEN not in json.dumps(view)
    assert APP_TOKEN not in json.dumps(view)
    assert slack.socket.urls == ["wss://fake.slack.test/link"]


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (
            {"botToken": "", "appToken": APP_TOKEN},
            {
                "bot": "Paste the bot token. Copy the Bot User OAuth Token from the app's OAuth & "
                "Permissions page."
            },
        ),
        (
            {"botToken": BOT_TOKEN, "appToken": "xoxb-wrong"},
            {
                "app": "An app token starts with xapp-. Make one under the app's Basic "
                "Information → App-Level Tokens, with the connections:write scope."
            },
        ),
    ],
)
def test_a_token_that_wont_do_says_why_and_nothing_is_saved(
    app_client: TestClient,
    secrets: MemorySecretStore,
    tokens: dict[str, str],
    expected: dict[str, str],
) -> None:
    response = app_client.put("/api/slack/tokens", json=tokens)
    assert response.status_code == 400
    assert response.json()["detail"] == expected
    assert secrets.values == {}


@pytest.mark.parametrize(
    ("slack", "expected"),
    [
        (
            Slack(bot="invalid_auth"),
            {
                "bot": "Slack doesn't recognise this bot token. Copy the Bot User OAuth Token "
                "from the app's OAuth & Permissions page."
            },
        ),
        (
            Slack(app="missing_scope"),
            {
                "app": "This app token lacks the connections:write scope. Make one under the "
                "app's Basic Information → App-Level Tokens, with the connections:write scope."
            },
        ),
    ],
)
def test_slack_refusing_a_token_is_said_in_words(
    app_client: TestClient, secrets: MemorySecretStore, expected: dict[str, str]
) -> None:
    response = app_client.put("/api/slack/tokens", json=TOKENS)
    assert response.status_code == 400
    assert response.json()["detail"] == expected
    assert secrets.values == {}


def test_the_owner_claims_it_and_then_it_answers_over_socket_mode(
    app_client: TestClient, slack: Slack
) -> None:
    app_client.put("/api/slack/tokens", json=TOKENS)
    until(lambda: app_client.get("/api/slack").json()["state"] == "connected", "connected")
    claim = app_client.post("/api/slack/claim").json()
    assert len(claim["code"]) == 6
    assert claim["code"].isdigit()
    assert app_client.get("/api/slack").json()["claimExpiresAt"] == claim["expiresAt"]

    acked = slack.socket.event(dm(f"claim {claim['code']}", "1.0"))
    until(lambda: slack.messages.messages, "the claim's answer")
    assert acked in slack.socket.sockets[-1].acks
    assert slack.messages.words() == [
        "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
    ]
    assert app_client.get("/api/slack").json()["owner"] == OWNER

    slack.socket.event(dm("what's on today?", "2.0"))
    until(
        lambda: any(m.words.startswith("qbot: Answer to") for m in slack.messages.messages),
        "the answer",
    )
    posts = [(method, token) for method, token in slack.calls if method == "chat.postMessage"]
    assert posts
    assert all(token == BOT_TOKEN for _, token in posts)


def test_a_dropped_connection_is_opened_again(app_client: TestClient, slack: Slack) -> None:
    service: SlackService = _service(app_client)
    service.retry_first = 0.01
    app_client.put("/api/slack/tokens", json=TOKENS)
    until(lambda: len(slack.socket.sockets) == 1, "a connection")
    slack.socket.drop()
    until(lambda: len(slack.socket.sockets) == 2, "a second connection")
    assert slack.socket.sockets[0].closed


def test_forgetting_the_owner_and_disconnecting(
    app_client: TestClient, secrets: MemorySecretStore, slack: Slack
) -> None:
    app_client.put("/api/slack/tokens", json=TOKENS)
    until(lambda: app_client.get("/api/slack").json()["state"] == "connected", "connected")
    code = app_client.post("/api/slack/claim").json()["code"]
    slack.socket.event(dm(f"claim {code}", "1.0"))
    until(lambda: app_client.get("/api/slack").json()["owner"] == OWNER, "the owner")

    assert app_client.delete("/api/slack/owner").json()["owner"] is None
    slack.socket.event(dm("hello", "2.0"))
    until(lambda: len(slack.messages.messages) == 2, "an answer")
    assert slack.messages.words()[-1].startswith("qbot doesn't know who its owner is yet")

    view = app_client.delete("/api/slack/tokens").json()
    assert view["state"] == "off"
    assert secrets.values == {}
    assert app_client.post("/api/slack/claim").status_code == 409


def test_with_tokens_in_the_keychain_it_connects_as_the_app_starts(
    settings: Settings, clock: FakeClock, slack: Slack
) -> None:
    secrets = MemorySecretStore()
    secrets.values.update({"slack-bot-token": BOT_TOKEN, "slack-app-token": APP_TOKEN})
    with local_client(
        settings,
        clock=clock,
        secret_store=secrets,
        slack_transport=slack.transport,
        slack_connect=slack.socket.connect,
    ) as client:
        service: SlackService = _service(client)
        until(lambda: service.state == "connected", "connected")
        assert service.workspace == "Kobi's"
