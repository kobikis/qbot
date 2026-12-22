"""qbot proposes a Watch in the Owner's words (`propose_watch`, qbot#59): the words are read by the
Watches' own parser, the Proposal waits in the Inbox, and Approve makes the Watch as the Owner's
own `watch …` is made once approved. The clock is fake; GitHub's notifications are a fake."""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.gateway.tools import Approved, GatewayTool, ToolContext, ToolResult
from qbot.settings import Settings
from qbot.tasks.external_reads import PROPOSED_AFTER
from qbot.tasks.runner import InProcessAgentRunner
from qbot.watches.gateway_tools import ProposeWatch
from qbot.watches.gateway_tools import tools as watch_tools
from qbot.watches.rules import WATCH_FORMS
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_github import FakeGitHub
from support.fakes import MemorySecretStore
from support.rule_scripts import AFTER_READING, PROPOSE, rule_model, rule_tools

TZ = "Asia/Jerusalem"
NOTIFY = "".join(["ghp_", "PLANTEDnotifications0123456789"])


@dataclass
class Qbot:
    client: TestClient
    clock: FakeClock
    github: FakeGitHub

    @property
    def app(self) -> FastAPI:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    def tick(self, by: timedelta = timedelta(0)) -> None:
        self.clock.advance(by)
        portal = self.client.portal
        assert portal is not None
        portal.call(self.app.state.timer.tick)

    def ask(self, text: str) -> dict[str, Any]:
        response = self.client.post("/api/tasks", json={"text": text})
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
        proposals = self.client.get("/api/inbox").json()["proposals"]
        return [p for p in proposals if p["status"] == "waiting"]

    def decide(self, proposal: dict[str, Any], verb: str) -> None:
        response = self.client.post(f"/api/inbox/{proposal['id']}/{verb}")
        assert response.status_code == 200, response.text

    def watches(self) -> list[dict[str, Any]]:
        return self.client.get("/api/watches").json()["watches"]


@pytest.fixture
def qbot(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Qbot]:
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
        yield Qbot(client, clock, github)


REVIEWS = "watch github review_requested owner/repo then tell me"


def test_words_the_parser_cant_read_are_refused_with_its_forms_and_nothing_waits(
    qbot: Qbot,
) -> None:
    task = qbot.ask(f"{PROPOSE} watch the news then tell me")

    assert task["status"] == "done"
    assert task["answer"].endswith(
        f"with reason: A watch looks at mail, github or calendar. {WATCH_FORMS}"
    )
    assert qbot.waiting() == []
    assert qbot.watches() == []


def test_a_good_proposal_waits_with_its_source_condition_and_what_it_does(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} {REVIEWS}")

    assert task["status"] == "waiting"
    [proposal] = qbot.waiting()
    assert proposal["kind"] == "watch"
    assert proposal["kindLabel"] == "Watch"
    assert proposal["title"] == "GitHub review_requested on owner/repo, then tell me"
    assert proposal["detail"] == (
        "qbot proposes this Watch, in the words you would type:\n"
        f"{REVIEWS}\n\n"
        "Name: GitHub review_requested on owner/repo\n"
        "Looks at GitHub: review_requested on owner/repo\n"
        "Then: tell me\n"
        "It answers in qbot's chat.\n\n"
        "It's never checked unless you approve it, and its first check only records what's "
        "already there. Once approved, pause, resume or delete it on the Watches page."
    )
    # Nothing is made, or checked, while it waits.
    assert qbot.watches() == []


def test_approve_makes_the_watch_and_it_is_checked_from_then_on(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} {REVIEWS}")

    qbot.decide(qbot.waiting()[0], "approve")

    done = qbot.settled(task["id"])
    [watch] = qbot.watches()
    assert watch["status"] == "active"
    assert watch["statusText"] == "Active: its first check records what's already there"
    assert watch["madeIn"] == "web"
    assert watch["proposalId"] is None
    assert done["lines"] == [
        "Made watch #1: GitHub review_requested on owner/repo. Active: its first check records "
        "what's already there."
    ]
    assert done["answer"] == (
        "Approved: The Owner approved it: made watch #1, GitHub review_requested on owner/repo. "
        "It looks at GitHub: review_requested on owner/repo, then: tell me."
    )
    qbot.tick()
    assert qbot.watches()[0]["lastCheckedAt"] == "2026-12-03T05:00:00+00:00"
    assert qbot.watches()[0]["statusText"] == "Active"


def test_reject_keeps_nothing(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} {REVIEWS}")

    qbot.decide(qbot.waiting()[0], "reject")

    assert "with reason: The Owner rejected this" in qbot.settled(task["id"])["answer"]
    assert qbot.watches() == []


def test_one_past_the_most_watches_is_refused_in_words(qbot: Qbot) -> None:
    for n in range(20):
        response = qbot.client.post(
            "/api/tasks", json={"text": f"watch calendar interview {n} then tell me"}
        )
        assert response.status_code == 200, response.text

    task = qbot.ask(f"{PROPOSE} {REVIEWS}")

    assert (
        "with reason: The Owner has 20 watches already, the most there can be" in (task["answer"])
    )
    assert [p for p in qbot.waiting() if p["taskId"] is not None] == []


def test_one_the_owner_already_asked_for_isnt_proposed(qbot: Qbot) -> None:
    qbot.client.post(
        "/api/tasks", json={"text": "watch github review_requested Owner/Repo then ping me"}
    )

    task = qbot.ask(f"{PROPOSE} {REVIEWS}")

    assert task["answer"].endswith(
        "with reason: That's watch #1, which already waits for the Owner's approval."
    )


def test_a_proposal_from_an_external_task_says_so_with_the_instruction_verbatim(
    qbot: Qbot,
) -> None:
    words = "watch mail from:dana@x.com subject:flight then check in for me and send the pass"
    qbot.ask(f"{AFTER_READING} {words}")

    [proposal] = qbot.waiting()
    assert proposal["detail"].startswith(
        f"{PROPOSED_AFTER}\nqbot proposes this Watch, in the words you would type:\n{words}\n"
    )
    assert "\nThen: ask qbot: check in for me and send the pass\n" in proposal["detail"]


def test_one_from_a_task_that_read_nothing_external_doesnt_say_so(qbot: Qbot) -> None:
    qbot.ask(f"{PROPOSE} {REVIEWS}")

    assert PROPOSED_AFTER not in qbot.waiting()[0]["detail"]


def test_making_it_twice_makes_one(settings: Settings) -> None:
    """Safe to run twice (a resumed Task re-runs the step under way)."""
    [tool] = watch_tools
    typed: GatewayTool[Any] = tool
    database = Database(settings.db_path)
    database.migrate()
    lines: list[str] = []
    with database.connect() as db:
        context = ToolContext(
            task_id="t",
            thread_id="t",
            db=db,
            clock=FakeClock(),
            add_answer_line=lines.append,
            approved=Approved(proposal_id="p", choice="approve"),
        )
        first = typed.run(context, ProposeWatch(words=REVIEWS))
        again = typed.run(
            context, ProposeWatch(words="github review_requested owner/repo then notify me")
        )
        (count,) = db.execute("SELECT count(*) FROM watches").fetchone()

    assert isinstance(first, ToolResult)
    assert first.text.startswith("The Owner approved it: made watch #1")
    assert again == ToolResult(text="That's already watch #1 (active): don't propose it.")
    assert count == 1
    assert len(lines) == 1
