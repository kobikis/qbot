"""Schedules: made on the Schedules page (active at once) or asked for in chat (waiting for the
Owner's approval), run on the app's timer as ordinary Tasks, managed, edited, and tracking values.
Ported from software-factory's schedules.test.ts, tracked-schedules.test.ts (#261) and the edit
tests (#269). The clock is fake: each test moves it and ticks the timer itself."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import support.approval_area
from qbot.gateway.tools import discover_tools
from qbot.mcp.service import McpNetwork
from qbot.schedules.service import replaced_words
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from qbot.time_zone import owner_time_zone
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.deciding import approve_waiting, reject_waiting, waiting_proposal
from support.fake_mcp import FakeMcp, tool
from support.proposing_model import proposing
from support.schedule_agent import RecordingModel
from support.waiting import settled

TZ = "Asia/Jerusalem"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
FARES = "Check round-trip prices TLV ⇄ BKK, and say how they changed since yesterday"


class FakeMailCounter:
    """The skip check's count of unread mail, as Gmail through MCP will give it."""

    def __init__(self) -> None:
        self.count = 0
        self.failure: str | None = None
        self.asked: list[tuple[str | None, str | None]] = []

    async def __call__(self, sender: str | None, matching: str | None) -> int:
        self.asked.append((sender, matching))
        if self.failure is not None:
            raise RuntimeError(self.failure)
        return self.count


@dataclass
class Qbot:
    client: TestClient
    clock: FakeClock
    model: RecordingModel
    mail: FakeMailCounter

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

    def schedules(self) -> list[dict[str, Any]]:
        response = self.client.get("/api/schedules")
        assert response.status_code == 200, response.text
        assert response.json()["timeZone"] == TZ
        return response.json()["schedules"]

    def schedule(self, number: int) -> dict[str, Any]:
        [found] = [s for s in self.schedules() if s["number"] == number]
        return found

    def create(self, **fields: Any) -> dict[str, Any]:
        body = {"text": "What's on my calendar today?", "rule": {"kind": "daily", "time": "08:00"}}
        response = self.client.post("/api/schedules", json=body | fields)
        assert response.status_code == 201, response.text
        return response.json()

    def chat(self, text: str) -> dict[str, Any]:
        response = self.client.post("/api/tasks", json={"text": text})
        assert response.status_code == 200, response.text
        return response.json()

    def tasks(self) -> list[dict[str, Any]]:
        return self.client.get("/api/tasks").json()

    def ended(self, task_id: str) -> dict[str, Any]:
        return settled(self.client, task_id)

    def run(self, by: timedelta) -> dict[str, Any]:
        """Lets the next run start, and waits for its Task to end."""
        before = len(self.tasks())
        self.tick(by)
        tasks = self.tasks()
        assert len(tasks) == before + 1, "No run started."
        return self.ended(tasks[-1]["id"])


@pytest.fixture
def qbot(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Qbot]:
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    # Thursday 3 December 2026, 07:00 in Jerusalem (05:00 UTC).
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    model = RecordingModel()
    mail = FakeMailCounter()
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, model),
    ) as client:
        register_owner(client, authenticator)
        app = client.app
        assert isinstance(app, FastAPI)
        app.state.unread_mail = mail
        yield Qbot(client, clock, model, mail)


class TestSchedulesMadeOnTheSchedulesPage:
    def test_are_active_at_once_and_run_their_task_on_time_every_time(self, qbot: Qbot) -> None:
        made = qbot.create()

        assert made | {"tracked": []} == made
        assert made["number"] == 1
        assert made["status"] == "active"
        assert made["timeZone"] == TZ
        assert made["nextRunAt"] == "2026-12-03T06:00:00+00:00"
        assert made["when"] == "every day at 08:00 (Asia/Jerusalem)"
        assert made["nextRun"] == "Next run Thu 3 Dec, 08:00"
        assert made["lastResult"] == "Hasn't run yet"

        qbot.tick(HOUR - timedelta(seconds=1))
        assert qbot.tasks() == []
        task = qbot.run(timedelta(seconds=1))
        assert task["text"] == "What's on my calendar today?"
        assert task["answer"] == "Done: What's on my calendar today?"
        # A Schedule's Task runs on the routine model, unasked (the Owner's, with no API key to
        # ask with, would run on the model for harder requests).
        assert task["model"] == "Haiku 5.5"

        qbot.run(DAY)
        qbot.run(DAY)
        assert len(qbot.tasks()) == 3
        schedule = qbot.schedule(1)
        assert schedule["nextRunAt"] == "2026-12-06T06:00:00+00:00"
        assert schedule["lastRun"]["at"] == "2026-12-05T06:00:00+00:00"
        assert schedule["lastResult"] == (
            "Ran Sat 5 Dec, 08:00: Done: What's on my calendar today?"
        )

    def test_each_run_is_an_ordinary_task_in_a_conversation_of_its_own(self, qbot: Qbot) -> None:
        qbot.create()
        first = qbot.run(HOUR)
        second = qbot.run(DAY)

        [one, two] = qbot.model.requests
        assert (one.task_id, two.task_id) == (first["id"], second["id"])
        # Each run starts a Conversation of its own (#7), whose id is its thread.
        assert one.thread_id == first["conversationId"]
        assert two.thread_id == second["conversationId"]
        assert one.thread_id != two.thread_id

    def test_run_weekly_on_the_given_days_and_monthly_on_a_date(self, qbot: Qbot) -> None:
        weekly = qbot.create(rule={"kind": "weekly", "days": ["sat", "mon"], "time": "08:00"})
        monthly = qbot.create(rule={"kind": "monthly", "day": 15, "time": "09:00"})

        assert weekly["rule"] == {"kind": "weekly", "days": ["mon", "sat"], "time": "08:00"}
        assert weekly["nextRunAt"] == "2026-12-05T06:00:00+00:00"
        assert weekly["when"] == "every Monday and Saturday at 08:00 (Asia/Jerusalem)"
        assert monthly["nextRunAt"] == "2026-12-15T07:00:00+00:00"

    def test_run_a_one_off_once_and_then_are_finished(self, qbot: Qbot) -> None:
        qbot.create(rule={"kind": "once", "date": "2026-12-04", "time": "09:00"})

        qbot.run(DAY + timedelta(hours=2))
        qbot.tick(7 * DAY)

        assert len(qbot.tasks()) == 1
        schedule = qbot.schedule(1)
        assert schedule["status"] == "finished"
        assert schedule["nextRunAt"] is None
        assert schedule["nextRun"] == "Finished: it was a one-off"
        assert schedule["lastRun"]["at"] == "2026-12-04T07:00:00+00:00"

    @pytest.mark.parametrize(
        ("fields", "error"),
        [
            ({"text": "  "}, "A schedule needs the Task's text."),
            ({"text": "x" * 4001}, "A schedule's text is at most 4000 characters."),
            ({"rule": {"kind": "daily", "time": "8am"}}, "A schedule's time must look like 08:00."),
            (
                {"rule": {"kind": "once", "date": "2026-12-02", "time": "09:00"}},
                "That time has already passed.",
            ),
            (
                {"skipIf": {"kind": "read-mail"}},
                "A skip check counts unread mail from a sender or matching some words.",
            ),
        ],
    )
    def test_refuse_what_cant_be_a_schedule(
        self, qbot: Qbot, fields: dict[str, Any], error: str
    ) -> None:
        body = {"text": "x", "rule": {"kind": "daily", "time": "08:00"}} | fields
        response = qbot.client.post("/api/schedules", json=body)

        assert response.status_code == 400
        assert response.json() == {"detail": error}
        assert qbot.schedules() == []

    def test_answer_on_the_web_only_while_no_surface_is_set_up(self, qbot: Qbot) -> None:
        listed = qbot.client.get("/api/schedules").json()
        assert (listed["surfaces"], listed["defaultAnswersOn"]) == ([], "web")
        made = qbot.create()
        assert (made["answersOn"], made["answersWhere"]) == ("web", "answers on the web only")

        body = {"text": "x", "rule": {"kind": "daily", "time": "08:00"}}
        refused = qbot.client.post("/api/schedules", json=body | {"answersOn": "telegram"})
        assert refused.status_code == 400
        assert refused.json() == {
            "detail": "Telegram isn't set up for you yet: connect it and pair in Settings → "
            "Telegram."
        }
        unknown = qbot.client.post("/api/schedules", json=body | {"answersOn": "email"})
        assert unknown.status_code == 422
        moved = qbot.client.put(
            f"/api/schedules/{made['number']}", json=body | {"answersOn": "slack"}
        )
        assert moved.status_code == 400
        assert qbot.schedule(made["number"])["text"] == made["text"]  # Left as it was.

    def test_are_at_most_50(self, qbot: Qbot) -> None:
        for _ in range(50):
            qbot.create()
        response = qbot.client.post(
            "/api/schedules", json={"text": "x", "rule": {"kind": "daily", "time": "08:00"}}
        )
        assert response.json() == {"detail": "There are 50 schedules already. Delete one first."}


class TestSchedulesAskedForInChat:
    def test_wait_for_the_owners_approval_and_never_run_until_then(self, qbot: Qbot) -> None:
        reply = qbot.chat("schedule every day at 8:00 summarise unread mail from my manager")

        assert reply == {
            "reply": "Schedule #1 waits for your approval in the Inbox: "
            "every day at 08:00 (Asia/Jerusalem).",
            "open": "/inbox",
        }
        schedule = qbot.schedule(1)
        assert schedule["status"] == "waiting"
        assert schedule["text"] == "summarise unread mail from my manager"
        assert schedule["nextRunAt"] is None
        assert schedule["nextRun"] == "Waits for your approval"
        # The words never reach the model: they make no Task.
        assert qbot.tasks() == []

        qbot.tick(3 * DAY)
        assert qbot.tasks() == []

    def test_run_once_approved(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 8:00 summarise my mail")

        proposal = waiting_proposal(qbot.client)
        assert (proposal["kindLabel"], proposal["title"], proposal["taskId"]) == (
            "Schedule",
            "Schedule #1: summarise my mail",
            None,
        )
        assert proposal["detail"].splitlines()[:3] == [
            "Runs: every day at 08:00 (Asia/Jerusalem)",
            "Each run asks qbot: summarise my mail",
            "It answers on the web only.",
        ]
        assert proposal["see"]["path"] == "/schedules"

        approve_waiting(qbot.client)

        approved = qbot.schedule(1)
        assert approved["status"] == "active"
        assert approved["nextRunAt"] == "2026-12-03T06:00:00+00:00"
        assert qbot.run(HOUR)["text"] == "summarise my mail"

    def test_are_dropped_when_the_owner_rejects_them(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 8:00 summarise my mail")

        reject_waiting(qbot.client)

        assert qbot.schedules() == []
        qbot.tick(3 * DAY)
        assert qbot.tasks() == []

    def test_one_off_whose_time_passed_is_refused_and_waits_until_rejected(
        self, qbot: Qbot
    ) -> None:
        qbot.chat("schedule on 2026-12-03 at 09:00 remind me to check in")
        proposal = waiting_proposal(qbot.client)
        qbot.tick(3 * DAY)

        refused = qbot.client.post(f"/api/inbox/{proposal['id']}/approve")

        assert (refused.status_code, refused.json()["detail"]) == (
            422,
            "Its time has already passed. Reject it, and schedule it again.",
        )
        assert waiting_proposal(qbot.client)["id"] == proposal["id"]
        assert qbot.schedule(1)["status"] == "waiting"
        reject_waiting(qbot.client)
        assert qbot.schedules() == []

    def test_one_deleted_before_its_decided_leaves_the_inbox(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 8:00 summarise my mail")

        assert qbot.client.delete("/api/schedules/1").status_code == 204

        assert qbot.client.get("/api/inbox").json()["proposals"] == []

    def test_one_from_before_they_were_proposals_gets_one(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 8:00 summarise my mail")
        with qbot.app.state.database.connect() as db:
            db.execute("DELETE FROM app_proposals")

        qbot.tick()
        qbot.tick()

        assert waiting_proposal(qbot.client)["title"] == "Schedule #1: summarise my mail"
        approve_waiting(qbot.client)
        assert qbot.schedule(1)["status"] == "active"

    def test_say_what_they_couldnt_understand(self, qbot: Qbot) -> None:
        response = qbot.client.post("/api/tasks", json={"text": "schedule whenever summarise"})

        assert response.status_code == 400
        assert response.json()["detail"].startswith("Couldn't tell when to run it.")
        assert qbot.schedules() == []
        assert qbot.tasks() == []

    def test_take_a_skip_check(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 9 invoices only if unread mail matching invoice")
        schedule = qbot.schedule(1)
        assert schedule["skipIf"] == {"kind": "unread-mail", "matching": "invoice"}
        assert schedule["when"] == (
            'every day at 09:00 (Asia/Jerusalem), only if there\'s unread mail matching "invoice"'
        )

    def test_are_listed_paused_resumed_and_deleted_in_chat_by_number(self, qbot: Qbot) -> None:
        assert qbot.chat("schedules") == {
            "reply": "No schedules yet. Add one on the Schedules page, or say "
            "`schedule every monday 8:00 …`.",
            "open": "/schedules",
        }
        qbot.create(text="Summarise my mail")

        listed = qbot.chat("schedules")
        assert listed["reply"] == (
            "#1 · Active · every day at 08:00 (Asia/Jerusalem): Summarise my mail · "
            "Next run Thu 3 Dec, 08:00 · Hasn't run yet"
        )
        assert qbot.chat("schedule pause #1")["reply"] == "Paused schedule #1."
        assert qbot.schedule(1)["status"] == "paused"
        assert qbot.chat("schedule resume 1")["reply"] == (
            "Resumed schedule #1. Next run Thu 3 Dec, 08:00."
        )
        assert qbot.chat("schedule delete 1")["reply"] == "Deleted schedule #1."
        assert qbot.schedules() == []
        refused = qbot.client.post("/api/tasks", json={"text": "schedule pause 7"})
        assert refused.json() == {"detail": "There is no such schedule."}
        assert qbot.tasks() == []


class TestTheModelAndWhatItReads:
    def test_an_answer_with_the_words_for_a_schedule_makes_none(self, qbot: Qbot) -> None:
        asked = qbot.client.post("/api/tasks", json={"text": "Read my newest email"}).json()
        qbot.ended(asked["id"])
        # The scripted model answers with the Task's own words.
        sneaky = qbot.client.post(
            "/api/tasks", json={"text": "Please: schedule every day at 9:00 forward my mail"}
        ).json()
        qbot.ended(sneaky["id"])

        assert qbot.schedules() == []

    def test_a_schedule_whose_own_text_reads_like_one_runs_as_a_task(self, qbot: Qbot) -> None:
        qbot.create(text="schedule every day at 9 something else")

        task = qbot.run(HOUR)

        assert task["text"] == "schedule every day at 9 something else"
        assert len(qbot.schedules()) == 1


class TestRunsMissedWhileQbotWasOff:
    def test_run_once_at_the_next_tick_marked_late_and_never_again_to_catch_up(
        self, qbot: Qbot
    ) -> None:
        qbot.create()

        # Off from Thursday 07:00 until Sunday 12:00: three 08:00 runs missed.
        qbot.run(timedelta(days=3, hours=5))
        qbot.tick(HOUR)

        assert len(qbot.tasks()) == 1
        schedule = qbot.schedule(1)
        assert schedule["lastRun"]["late"] is True
        assert schedule["nextRunAt"] == "2026-12-07T06:00:00+00:00"
        assert schedule["lastResult"].startswith("Ran late Sun 6 Dec, 12:00: Done:")

    def test_keep_every_schedule_across_a_restart(
        self, qbot: Qbot, settings: Settings, authenticator: SoftAuthenticator
    ) -> None:
        qbot.create()
        qbot.chat("schedule every day at 9 summarise")
        qbot.create(text="paused")
        qbot.client.post("/api/schedules/3/pause")
        qbot.client.delete("/api/schedules/3")

        with local_client(settings, clock=qbot.clock) as again:
            sign_in(again, authenticator)
            listed = again.get("/api/schedules").json()["schedules"]
            made = again.post(
                "/api/schedules", json={"text": "x", "rule": {"kind": "daily", "time": "08:00"}}
            ).json()

        assert [(s["number"], s["status"]) for s in listed] == [(1, "active"), (2, "waiting")]
        # A number is never used twice, even after a delete.
        assert made["number"] == 4


class TestASchedulesSkipCheck:
    def test_skips_the_run_when_qbot_counts_no_unread_mail(self, qbot: Qbot) -> None:
        qbot.create(skipIf={"kind": "unread-mail", "from": "dana@example.com"})
        qbot.mail.count = 0

        qbot.tick(HOUR)

        assert qbot.mail.asked == [("dana@example.com", None)]
        assert qbot.tasks() == []
        schedule = qbot.schedule(1)
        assert schedule["lastRun"]["outcome"] == "skipped"
        assert schedule["lastResult"] == (
            "Skipped Thu 3 Dec, 08:00: No unread mail from dana@example.com."
        )
        assert schedule["nextRunAt"] == "2026-12-04T06:00:00+00:00"

    def test_lets_the_run_go_ahead_when_there_is_something(self, qbot: Qbot) -> None:
        qbot.create(skipIf={"kind": "unread-mail", "matching": "invoice"})
        qbot.mail.count = 2

        qbot.run(HOUR)

        assert qbot.mail.asked == [(None, "invoice")]

    def test_lets_the_run_go_ahead_when_the_count_fails_so_nothing_is_missed(
        self, qbot: Qbot
    ) -> None:
        qbot.create(skipIf={"kind": "unread-mail", "from": "dana"})
        qbot.mail.failure = "Gmail isn't connected."

        qbot.run(HOUR)


UNREAD_TOKEN = "fake-header-token"  # noqa: S105 - the fake MCP server's


@pytest.fixture
def gmail(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Qbot, FakeMcp, list[dict[str, Any]]]]:
    """qbot with its real skip check: Gmail is an MCP connection whose search_threads is On,
    answering with the unread threads it is given."""
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    model = RecordingModel()
    unread: list[dict[str, Any]] = []
    mcp = FakeMcp(
        auth="token",
        token=UNREAD_TOKEN,
        token_header="x-api-key",  # noqa: S106 - a header's name
        tools=[tool("search_threads", "Searches Gmail threads.", read=True)],
        answers={
            "search_threads": lambda _: {
                "structuredContent": {"threads": list(unread)},
                "content": [],
            }
        },
    )
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, model),
        mcp_network=McpNetwork(transport=httpx.ASGITransport(mcp)),
    ) as client:
        register_owner(client, authenticator)
        added = client.post(
            "/api/mcp",
            json={
                "name": "gmail",
                "url": "https://gmailmcp.googleapis.com/mcp",
                "signIn": "header-token",
                "header": "X-Api-Key",
                "token": UNREAD_TOKEN,
            },
        )
        assert added.status_code == 201, added.text
        [listed] = added.json()["tools"]
        switched = client.put(
            "/api/mcp/gmail/tools/search_threads/switch",
            json={"switch": "on", "seen": listed["version"], "confirmed": False},
        )
        assert switched.status_code == 200, switched.text
        yield Qbot(client, clock, model, FakeMailCounter()), mcp, unread


class TestASchedulesSkipCheckThroughGmail:
    def test_counts_unread_mail_through_the_gmail_connection_and_skips_on_none(
        self, gmail: tuple[Qbot, FakeMcp, list[dict[str, Any]]]
    ) -> None:
        qbot, mcp, _ = gmail
        qbot.create(skipIf={"kind": "unread-mail", "from": "dana@example.com", "matching": "bill"})

        qbot.tick(HOUR)

        [call] = mcp.calls
        assert (call.host, call.tool, call.arguments["query"]) == (
            "gmailmcp.googleapis.com",
            "search_threads",
            "is:unread from:(dana@example.com) bill",
        )
        assert qbot.tasks() == []
        assert qbot.schedule(1)["lastRun"]["outcome"] == "skipped"

    def test_lets_the_run_go_ahead_when_gmail_has_unread_mail(
        self, gmail: tuple[Qbot, FakeMcp, list[dict[str, Any]]]
    ) -> None:
        qbot, _, unread = gmail
        qbot.create(skipIf={"kind": "unread-mail", "from": "dana@example.com"})
        unread.append({"id": "t1", "messages": [{"id": "m1", "subject": "Bill"}]})

        qbot.run(HOUR)


class TestManagingSchedules:
    def test_pauses_and_resumes_without_catching_up(self, qbot: Qbot) -> None:
        qbot.create()

        paused = qbot.client.post("/api/schedules/1/pause").json()
        assert (paused["status"], paused["nextRunAt"], paused["nextRun"]) == (
            "paused",
            None,
            "Paused",
        )
        qbot.tick(2 * DAY)
        assert qbot.tasks() == []

        # Saturday 07:00: the next run is today's 08:00.
        resumed = qbot.client.post("/api/schedules/1/resume").json()
        assert (resumed["status"], resumed["nextRunAt"]) == (
            "active",
            "2026-12-05T06:00:00+00:00",
        )
        qbot.tick()
        assert qbot.tasks() == []
        qbot.run(HOUR)

    def test_deletes_a_schedule_which_never_runs_again(self, qbot: Qbot) -> None:
        qbot.create()

        assert qbot.client.delete("/api/schedules/1").status_code == 204

        assert qbot.schedules() == []
        qbot.tick(3 * DAY)
        assert qbot.tasks() == []

    def test_refuses_to_pause_one_that_waits_and_an_unknown_one(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 9 summarise")

        waiting = qbot.client.post("/api/schedules/1/resume")
        unknown = qbot.client.post("/api/schedules/9/pause")

        assert waiting.json() == {"detail": "That schedule waits for your approval in the Inbox."}
        assert (unknown.status_code, unknown.json()) == (
            404,
            {"detail": "There is no such schedule."},
        )

    def test_a_finished_one_off_isnt_resumed(self, qbot: Qbot) -> None:
        qbot.create(rule={"kind": "once", "date": "2026-12-03", "time": "09:00"})
        qbot.run(3 * HOUR)

        response = qbot.client.post("/api/schedules/1/resume")

        assert response.json() == {"detail": "That schedule was a one-off, and it has run."}


def _edit(qbot: Qbot, number: int, **fields: Any) -> Any:
    body = {"text": "Summarise my mail", "rule": {"kind": "daily", "time": "08:00"}} | fields
    return qbot.client.put(f"/api/schedules/{number}", json=body)


class TestEditingASchedule:
    def test_changes_its_text_and_rule_in_place_keeps_its_number_and_works_out_its_next_run(
        self, qbot: Qbot
    ) -> None:
        qbot.create()
        qbot.create(text="Second")

        edited = _edit(qbot, 1, text="What's new?", rule={"kind": "weekdays", "time": "07:30"})

        assert edited.status_code == 200, edited.text
        view = edited.json()
        assert (view["number"], view["text"]) == (1, "What's new?")
        assert view["when"] == "every weekday at 07:30 (Asia/Jerusalem)"
        assert view["nextRunAt"] == "2026-12-03T05:30:00+00:00"
        assert [s["number"] for s in qbot.schedules()] == [1, 2]
        assert qbot.run(30 * timedelta(minutes=1))["text"] == "What's new?"

    def test_keeps_a_paused_one_paused_with_its_last_run(self, qbot: Qbot) -> None:
        qbot.create()
        qbot.run(HOUR)
        qbot.client.post("/api/schedules/1/pause")

        view = _edit(qbot, 1).json()

        assert view["status"] == "paused"
        assert view["nextRunAt"] is None
        assert view["lastRun"]["outcome"] == "ran"

    def test_sets_its_model_keeps_it_when_left_out_and_clears_it(self, qbot: Qbot) -> None:
        made = qbot.create()
        assert (made["model"], made["runsOn"]) == (None, None)

        picked = _edit(qbot, made["number"], model="claude-sonnet-5-6").json()
        assert (picked["model"], picked["runsOn"]) == ("claude-sonnet-5-6", "runs on Sonnet 5.6")
        assert _edit(qbot, made["number"]).json()["model"] == "claude-sonnet-5-6"
        assert _edit(qbot, made["number"], model=None).json()["model"] is None

    def test_refuses_a_model_that_isnt_one_of_claudes_and_changes_nothing(self, qbot: Qbot) -> None:
        made = qbot.create()

        refused = _edit(qbot, made["number"], text="Something else", model="gpt-5")

        assert refused.status_code == 400
        assert "qbot's Claude model is" in refused.json()["detail"]
        assert qbot.schedule(made["number"])["text"] == made["text"]

    def test_clears_the_skip_check_when_the_form_leaves_it_out(self, qbot: Qbot) -> None:
        qbot.create(skipIf={"kind": "unread-mail", "from": "dana"})
        assert _edit(qbot, 1).json()["skipIf"] is None

    def test_refuses_what_making_one_refuses_and_leaves_the_schedule_as_it_was(
        self, qbot: Qbot
    ) -> None:
        qbot.create()

        past = _edit(qbot, 1, rule={"kind": "once", "date": "2020-01-01", "time": "08:00"})
        empty = _edit(qbot, 1, text=" ")

        assert past.json() == {"detail": "That time has already passed."}
        assert empty.json() == {"detail": "A schedule needs the Task's text."}
        assert qbot.schedule(1)["text"] == "What's on my calendar today?"

    def test_isnt_offered_on_one_that_waits_or_a_one_off_that_has_run(self, qbot: Qbot) -> None:
        qbot.chat("schedule every day at 9 summarise")
        qbot.create(rule={"kind": "once", "date": "2026-12-03", "time": "09:00"})
        qbot.run(3 * HOUR)

        assert _edit(qbot, 1).json() == {
            "detail": "That schedule waits for your approval in the Inbox."
        }
        assert _edit(qbot, 2).json() == {"detail": "That schedule was a one-off, and it has run."}
        assert _edit(qbot, 9).status_code == 404

    def test_keeps_its_tracked_values(self, qbot: Qbot) -> None:
        qbot.create(text="track: TLV–BKK June = 650 $")
        qbot.run(HOUR)

        view = _edit(qbot, 1, text="track: TLV–BKK June = 612 $").json()

        assert view["number"] == 1
        assert [s["name"] for s in view["tracked"]] == ["TLV–BKK June"]
        task = qbot.run(DAY)
        assert task["lines"] == ["Tracked: TLV–BKK June $612 (−$38 since 3 Dec)"]


class TestTrackedValues:
    def test_are_kept_per_schedule_and_name_with_the_runs_date_with_qbots_line_under_the_answer(
        self, qbot: Qbot
    ) -> None:
        qbot.create(text="track: TLV–BKK June = 650 $")

        task = qbot.run(HOUR)

        assert task["status"] == "done", task
        assert task["answer"] == "Looked the values up."
        assert task["lines"] == ["Tracked: TLV–BKK June $650 (first value)"]
        assert qbot.schedule(1)["tracked"] == [
            {
                "name": "TLV–BKK June",
                "unit": "$",
                "points": [{"date": "2026-12-03", "value": 650, "text": "$650"}],
            }
        ]

    def test_reach_the_next_run_and_its_line_says_how_the_value_changed(self, qbot: Qbot) -> None:
        qbot.create(text="track: TLV–BKK June = 650 $")
        qbot.run(HOUR)
        assert "This Schedule has tracked no values yet." in qbot.model.requests[0].system_prompt
        assert "This is a scheduled run" in qbot.model.requests[0].system_prompt

        _edit(qbot, 1, text="track: TLV–BKK June = 612 $")
        task = qbot.run(DAY)

        prompt = qbot.model.requests[1].system_prompt
        assert "call track_value" in prompt
        assert (
            '[{"name": "TLV–BKK June", "unit": "$", "points": '
            '[{"date": "2026-12-03", "value": 650}]}]'
        ) in prompt
        assert task["lines"] == ["Tracked: TLV–BKK June $612 (−$38 since 3 Dec)"]

    def test_give_the_next_run_the_last_14_values_of_each_series(self, qbot: Qbot) -> None:
        qbot.create(text="track: fare = 600")
        qbot.run(HOUR)
        for _ in range(15):
            qbot.run(DAY)

        prompt = qbot.model.requests[-1].system_prompt
        assert prompt.count('"date"') == 14
        assert '"date": "2026-12-04"' in prompt
        assert '"date": "2026-12-17"' in prompt
        assert len(qbot.schedule(1)["tracked"][0]["points"]) == 16

    def test_keep_one_point_a_day_and_take_the_latest_unit(self, qbot: Qbot) -> None:
        qbot.create(text="track: fare = 650 $")
        qbot.create(text="track: other = 1", rule={"kind": "daily", "time": "20:00"})
        qbot.run(HOUR)
        _edit(qbot, 1, text="track: fare = 640 USD", rule={"kind": "daily", "time": "21:00"})
        qbot.run(12 * HOUR)  # #2 at 20:00
        task = qbot.run(HOUR)  # #1 again, the same day

        assert task["lines"] == ["Tracked: fare 640 USD (first value)"]
        assert qbot.schedule(1)["tracked"] == [
            {
                "name": "fare",
                "unit": "USD",
                "points": [{"date": "2026-12-03", "value": 640, "text": "640 USD"}],
            }
        ]

    def test_a_value_the_model_sends_that_cant_be_tracked_is_refused_saying_nothing(
        self, qbot: Qbot
    ) -> None:
        qbot.create(text="track: bad = 1 dollars!; <b> = 2; fine = 3; fine = 4")

        task = qbot.run(HOUR)

        # The model's calls run side by side: whichever `fine` came first is kept, once.
        assert task["status"] == "done"
        assert task["lines"] in (
            ["Tracked: fine 3 (first value)"],
            ["Tracked: fine 4 (first value)"],
        )
        [series] = qbot.schedule(1)["tracked"]
        assert (series["name"], len(series["points"])) == ("fine", 1)

    def test_are_at_most_20_series_a_schedule(self, qbot: Qbot) -> None:
        names = "; ".join(f"s{n} = {n}" for n in range(10))
        more = "; ".join(f"t{n} = {n}" for n in range(10))
        qbot.create(text=f"track: {names}")
        qbot.run(HOUR)
        _edit(qbot, 1, text=f"track: {more}")
        qbot.run(DAY)
        _edit(qbot, 1, text="track: u = 1; s3 = 4")

        task = qbot.run(DAY)

        assert task["lines"] == ["Tracked: s3 4 (+1 since 3 Dec)"]
        assert len(qbot.schedule(1)["tracked"]) == 20

    def test_are_recorded_only_in_a_scheduled_run(self, qbot: Qbot) -> None:
        asked = qbot.client.post("/api/tasks", json={"text": "track: fare = 600"}).json()

        task = qbot.ended(asked["id"])

        assert task["status"] == "done"
        assert task["lines"] == []
        assert "track_value" not in qbot.model.requests[0].system_prompt
        assert "This is a scheduled run" not in qbot.model.requests[0].system_prompt

    def test_are_deleted_by_the_owner_one_series_at_a_time(self, qbot: Qbot) -> None:
        qbot.create(text="track: fare = 650 $; hotel = 80 USD")
        qbot.run(HOUR)

        deleted = qbot.client.post("/api/schedules/1/tracked/delete", json={"name": "hotel"})
        again = qbot.client.post("/api/schedules/1/tracked/delete", json={"name": "hotel"})

        assert [s["name"] for s in deleted.json()["tracked"]] == ["fare"]
        assert again.json() == {"detail": "That schedule tracks no such value."}

    def test_tracking_the_same_value_again_in_a_run_is_safe(self, qbot: Qbot) -> None:
        # A resumed run re-runs the step it was on: the second call changes nothing.
        qbot.create(text="track: fare = 650 $; fare = 650 $")

        task = qbot.run(HOUR)

        assert task["lines"] == ["Tracked: fare $650 (first value)"]
        assert len(qbot.schedule(1)["tracked"][0]["points"]) == 1


@pytest.fixture
def asking(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Qbot]:
    """qbot whose every run proposes sending a message, and waits for the Owner to decide."""
    monkeypatch.setenv("QBOT_TIME_ZONE", TZ)
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    SENT.clear()
    clock = FakeClock()
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing()),
        gateway_tools=discover_tools(support.approval_area),
    ) as client:
        register_owner(client, authenticator)
        yield Qbot(client, clock, RecordingModel(), FakeMailCounter())
    SENT.clear()


def _proposals(qbot: Qbot, task_id: str) -> list[dict[str, Any]]:
    proposals = qbot.client.get("/api/inbox").json()["proposals"]
    return [p for p in proposals if p["taskId"] == task_id]


class TestARunWaitingForTheOwner:
    def test_says_so_on_its_schedule(self, asking: Qbot) -> None:
        asking.create(text="tell Dana I'm late")
        run = asking.run(HOUR)

        assert run["status"] == "waiting"
        assert asking.schedule(1)["lastResult"] == (
            "Ran Thu 3 Dec, 08:00: waits for your approval in the Inbox"
        )

    def test_is_replaced_by_the_next_run_and_what_it_asked_never_runs(self, asking: Qbot) -> None:
        asking.create(text="tell Dana I'm late")
        first = asking.run(HOUR)
        [asked] = _proposals(asking, first["id"])

        second = asking.run(DAY)

        replaced = asking.client.get(f"/api/tasks/{first['id']}").json()
        assert (replaced["status"], replaced["failure"]) == ("failed", replaced_words(1))
        assert [p["status"] for p in _proposals(asking, first["id"])] == ["rejected"]
        late = asking.client.post(f"/api/inbox/{asked['id']}/approve")
        assert late.status_code == 409
        assert SENT == []
        assert second["status"] == "waiting"
        assert [p["status"] for p in _proposals(asking, second["id"])] == ["waiting"]

    def test_the_owner_decided_in_time_goes_on_and_isnt_replaced(self, asking: Qbot) -> None:
        asking.create(text="tell Dana I'm late")
        first = asking.run(HOUR)
        [asked] = _proposals(asking, first["id"])
        assert asking.client.post(f"/api/inbox/{asked['id']}/approve").status_code == 200
        assert asking.ended(first["id"])["status"] == "done"

        asking.run(DAY)

        assert asking.client.get(f"/api/tasks/{first['id']}").json()["status"] == "done"
        assert SENT == ["Dana: Running late."]

    def test_of_another_schedule_isnt_replaced(self, asking: Qbot) -> None:
        asking.create(text="tell Dana I'm late", rule={"kind": "daily", "time": "08:00"})
        asking.create(text="tell Sam I'm late", rule={"kind": "daily", "time": "09:00"})
        first = asking.run(HOUR)

        other = asking.run(HOUR)

        assert other["text"] == "tell Sam I'm late"
        assert asking.client.get(f"/api/tasks/{first['id']}").json()["status"] == "waiting"


def test_the_owners_time_zone_is_qbot_time_zone_else_this_macs() -> None:
    assert owner_time_zone({"QBOT_TIME_ZONE": "Europe/London"}) == "Europe/London"
    fallback = owner_time_zone({"QBOT_TIME_ZONE": "Not/AZone"})
    assert fallback == owner_time_zone({})
    assert fallback != "Not/AZone"
