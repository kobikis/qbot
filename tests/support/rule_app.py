"""The app for tests of Schedules and Watches qbot proposes (qbot#52): the agent in-process on
`support.rule_scripts`' models, qbot's tools and one that reads a web page, a fake clock at
Thursday 3 December 2026, 07:00 in Jerusalem, and a fake GitHub with a notifications token."""

import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.fake_github import FakeGitHub
from support.fakes import MemorySecretStore
from support.rule_scripts import rule_model, rule_tools

TZ = "Asia/Jerusalem"
NOTIFY = "".join(["ghp_", "PLANTEDnotifications0123456789"])


@dataclass
class RuleApp:
    client: TestClient
    clock: FakeClock
    settings: Settings
    github: FakeGitHub
    authenticator: SoftAuthenticator

    @property
    def app(self) -> FastAPI:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    def tick(self, by: timedelta = timedelta(0)) -> None:
        """Moves the clock on, and lets the timer run what's due."""
        self.clock.advance(by)
        portal = self.client.portal
        assert portal is not None
        portal.call(self.app.state.timer.tick)

    def sign_in(self) -> None:
        """Signs in again, as after the session ran out while the clock moved on."""
        sign_in(self.client, self.authenticator)

    def until[T](self, check: Callable[[], T | None]) -> T:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            found = check()
            if found:
                return found
            time.sleep(0.02)
        raise AssertionError("Timed out.")

    def ask(self, text: str, conversation: str | None = None) -> dict[str, Any]:
        """Asks qbot (in `conversation`, or a new one), and waits for the Task to settle (done,
        failed or waiting)."""
        body: dict[str, Any] = {"text": text}
        if conversation is not None:
            body["conversation"] = conversation
        response = self.client.post("/api/tasks", json=body)
        assert response.status_code == 201, response.text
        return self.settled(response.json()["id"])

    def settled(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.client.get(f"/api/tasks/{task_id}").json()
            if view["status"] != "working":
                return view
            time.sleep(0.02)
        raise AssertionError("The Task kept working.")

    def waiting(self) -> list[dict[str, Any]]:
        """qbot's Proposals waiting in the Inbox (not the Owner's own chat-made watches)."""
        proposals = self.client.get("/api/inbox").json()["proposals"]
        return [p for p in proposals if p["status"] == "waiting" and p["taskId"] is not None]

    def decide(self, proposal: dict[str, Any], verb: str) -> None:
        response = self.client.post(f"/api/inbox/{proposal['id']}/{verb}")
        assert response.status_code == 200, response.text

    def schedules(self) -> list[dict[str, Any]]:
        return self.client.get("/api/schedules").json()["schedules"]

    def watches(self) -> list[dict[str, Any]]:
        return self.client.get("/api/watches").json()["watches"]


@contextmanager
def rule_app(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Generator[RuleApp]:
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    # Thursday 3 December 2026, 07:00 in Jerusalem (05:00 UTC).
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    github = FakeGitHub()
    github.notifications = []
    secrets = MemorySecretStore()
    secrets.write("github-notifications-token", NOTIFY)
    with local_client(
        settings,
        clock=clock,
        secret_store=secrets,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, rule_model()),
        gateway_tools=rule_tools(),
        github_transport=github.transport(),
    ) as client:
        register_owner(client, authenticator)
        yield RuleApp(client, clock, settings, github, authenticator)
