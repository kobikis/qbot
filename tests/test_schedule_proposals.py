"""qbot proposes a Schedule in the Owner's words (`propose_schedule`, qbot#56): the words are read
by the Schedules' own parser, the Proposal waits in the Inbox, and Approve makes the Schedule as
the Owner's own `schedule …` is made once approved. The clock is fake."""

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
from qbot.schedules.gateway_tools import ProposeSchedule
from qbot.schedules.gateway_tools import tools as schedule_tools
from qbot.schedules.rules import NOT_WHEN
from qbot.settings import Settings
from qbot.tasks.external_reads import PROPOSED_AFTER
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.rule_scripts import AFTER_READING, PROPOSE, rule_model, rule_tools

TZ = "Asia/Jerusalem"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


@dataclass
class Qbot:
    client: TestClient
    clock: FakeClock
    settings: Settings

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

    def schedules(self) -> list[dict[str, Any]]:
        return self.client.get("/api/schedules").json()["schedules"]


@pytest.fixture
def qbot(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Qbot]:
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    # Thursday 3 December 2026, 07:00 in Jerusalem (05:00 UTC).
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, rule_model()),
        gateway_tools=rule_tools(),
    ) as client:
        register_owner(client, authenticator)
        yield Qbot(client, clock, settings)


def test_words_the_parser_cant_read_are_refused_in_its_words_and_nothing_waits(
    qbot: Qbot,
) -> None:
    task = qbot.ask(f"{PROPOSE} schedule sometime soon remind me to pack")

    assert task["status"] == "done"
    assert task["answer"].startswith("Rejected: ")
    assert task["answer"].endswith(f"with reason: {NOT_WHEN}")
    assert qbot.waiting() == []
    assert qbot.schedules() == []


def test_a_time_already_passed_or_too_many_schedules_are_refused(qbot: Qbot) -> None:
    passed = qbot.ask(f"{PROPOSE} schedule today at 6:00 remind me to pack")
    assert passed["answer"].endswith(
        "with reason: That time has already passed. Propose a time still to come."
    )

    for n in range(50):
        body = {"text": f"check {n}", "rule": {"kind": "daily", "time": "08:00"}}
        assert qbot.client.post("/api/schedules", json=body).status_code == 201
    full = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my mail")
    assert "with reason: The Owner has 50 schedules already" in full["answer"]
    assert qbot.waiting() == []


def test_a_good_proposal_waits_in_the_inbox_with_its_words_and_when_it_runs(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule tomorrow at 6:30 remind me to check in for my flight")

    assert task["status"] == "waiting"
    [proposal] = qbot.waiting()
    assert proposal["kind"] == "schedule"
    assert proposal["kindLabel"] == "Schedule"
    assert proposal["approveLabel"] == "Approve"
    assert proposal["title"] == "once, on 2026-12-04 at 06:30: remind me to check in for my flight"
    assert proposal["detail"] == (
        "qbot proposes this Schedule, in the words you would type:\n"
        "schedule tomorrow at 6:30 remind me to check in for my flight\n\n"
        "Runs: once, on 2026-12-04 at 06:30 (Asia/Jerusalem)\n"
        "First run: Fri 4 Dec, 06:30\n"
        "Each run asks qbot: remind me to check in for my flight\n"
        "It answers on the web only.\n\n"
        "It never runs unless you approve it. Once approved, pause, edit or delete it on the "
        "Schedules page."
    )
    # Nothing is made while it waits.
    assert qbot.schedules() == []


def test_approve_makes_the_schedule_and_the_task_says_so(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my mail")
    [proposal] = qbot.waiting()

    qbot.decide(proposal, "approve")

    done = qbot.settled(task["id"])
    assert done["status"] == "done"
    [schedule] = qbot.schedules()
    assert schedule["status"] == "active"
    assert schedule["text"] == "summarise my mail"
    assert schedule["rule"] == {"kind": "daily", "time": "09:00"}
    assert schedule["madeIn"] == "chat"
    assert schedule["answersOn"] == "web"
    assert schedule["nextRunAt"] == "2026-12-03T07:00:00+00:00"
    assert done["lines"] == [
        "Made schedule #1: every day at 09:00 (Asia/Jerusalem). Next run Thu 3 Dec, 09:00."
    ]
    assert done["answer"] == (
        "Approved: The Owner approved it: made schedule #1, every day at 09:00 (Asia/Jerusalem). "
        "Next run Thu 3 Dec, 09:00."
    )


def test_reject_keeps_nothing(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my mail")
    [proposal] = qbot.waiting()

    qbot.decide(proposal, "reject")

    assert "with reason: The Owner rejected this" in qbot.settled(task["id"])["answer"]
    assert qbot.schedules() == []


def test_the_made_schedule_runs_on_its_own_clock_like_any_other(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule every day at 9 summarise my mail")
    qbot.decide(qbot.waiting()[0], "approve")
    qbot.settled(task["id"])

    qbot.tick(2 * HOUR + timedelta(minutes=1))

    run = next(t for t in qbot.client.get("/api/tasks").json() if t["id"] != task["id"])
    assert run["text"] == "summarise my mail"
    assert qbot.settled(run["id"])["answer"] == "Done: summarise my mail"
    database = Database(qbot.settings.db_path)
    with database.read() as db:
        (origin,) = db.execute(
            "SELECT origin FROM task_origins WHERE task_id = ?", (run["id"],)
        ).fetchone()
    # So it runs on the routine model (ADR-0006).
    assert origin == "schedule"


def test_tomorrow_means_the_day_after_the_proposal_whenever_it_is_approved(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule tomorrow at 18:00 remind me to pack")
    qbot.clock.advance(8 * HOUR)  # Approved later that day, still before the run.

    qbot.decide(qbot.waiting()[0], "approve")

    qbot.settled(task["id"])
    [schedule] = qbot.schedules()
    assert schedule["rule"] == {"kind": "once", "date": "2026-12-04", "time": "18:00"}


def test_one_approved_after_its_time_has_passed_makes_nothing_and_says_so(qbot: Qbot) -> None:
    task = qbot.ask(f"{PROPOSE} schedule today at 9:00 remind me to pack")
    qbot.clock.advance(3 * HOUR)

    qbot.decide(qbot.waiting()[0], "approve")

    done = qbot.settled(task["id"])
    assert qbot.schedules() == []
    assert done["lines"] == [
        "Couldn't make the schedule you approved: That time has already passed."
    ]


def test_a_proposal_from_a_task_that_read_external_content_says_so_first(qbot: Qbot) -> None:
    qbot.ask(f"{AFTER_READING} schedule tomorrow at 5:00 remind me to check in for my flight")

    [proposal] = qbot.waiting()
    assert proposal["detail"].startswith(
        f"{PROPOSED_AFTER}\nqbot proposes this Schedule, in the words you would type:\n"
        "schedule tomorrow at 5:00 remind me to check in for my flight\n"
    )


def test_one_from_a_task_that_read_nothing_external_doesnt(qbot: Qbot) -> None:
    qbot.ask(f"{PROPOSE} schedule tomorrow at 5:00 remind me to check in for my flight")

    [proposal] = qbot.waiting()
    assert PROPOSED_AFTER not in proposal["detail"]


def test_making_it_twice_makes_one(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Safe to run twice (a resumed Task re-runs the step under way)."""
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    tool: GatewayTool[Any] = next(t for t in schedule_tools if t.name == "propose_schedule")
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
        words = ProposeSchedule(words="every day at 9 summarise my mail")
        first = tool.run(context, words)
        again = tool.run(context, ProposeSchedule(words="daily 9:00 Summarise  my mail"))
        (count,) = db.execute("SELECT count(*) FROM schedules").fetchone()

    assert isinstance(first, ToolResult)
    assert first.text.startswith("The Owner approved it: made schedule #1")
    assert again == ToolResult(text="That's already schedule #1 (active): don't propose it.")
    assert count == 1
    assert len(lines) == 1
