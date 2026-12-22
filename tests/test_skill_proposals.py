"""Proposed Skills (qbot#15, ported from software-factory #264): Save as skill under an answer
starts a Task that drafts a SKILL.md and proposes it with `propose_skill`; the app checks the
draft strictly and shows it whole in the Inbox; Approve adds it, enabled. A Schedule's 5th
answered run that used no Skill offers once to save it as a Skill, and once that Skill is added,
offers to switch the Schedule to it. The agent runs in-process on fake models."""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

import support.closing_area
from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.closing_area.connections.gateway_tools import CALLS
from support.proposing_model import ProposingChatModel
from support.skill_model import DRAFTING, answers, drafted_skill, drafting_model, propose_call

DAY = timedelta(days=1)
FARES = "Check TLV–BKK fares for June"


class Models:
    """The model factory: drafting Tasks draft (or propose `skill` when set), the rest answer
    "Answer to <text>"; every request is remembered."""

    def __init__(self) -> None:
        self.requests: list[TaskRequest] = []
        self.skill: str | None = None
        self.other: Callable[[TaskRequest], BaseChatModel] = answers

    def __call__(self, request: TaskRequest) -> BaseChatModel:
        self.requests.append(request)
        return drafting_model(request, skill=self.skill) or self.other(request)


@dataclass
class Qbot:
    client: TestClient
    clock: FakeClock
    models: Models

    @property
    def app(self) -> FastAPI:
        app = self.client.app
        assert isinstance(app, FastAPI)
        return app

    def ask(self, text: str = FARES) -> dict[str, Any]:
        response = self.client.post("/api/tasks", json={"text": text})
        assert response.status_code == 201, response.text
        return self.settled(response.json()["id"])

    def settled(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.client.get(f"/api/tasks/{task_id}").json()
            if view["status"] not in ("working", "queued"):
                return view
            time.sleep(0.02)
        raise AssertionError("The Task kept working.")

    def save(self, task_id: str, name: str | None = None) -> dict[str, Any]:
        body = {"taskId": task_id} | ({} if name is None else {"name": name})
        response = self.client.post("/api/skills/save", json=body)
        assert response.status_code == 201, response.text
        return response.json()

    def save_refused(self, task_id: str, name: str | None = None) -> str:
        body = {"taskId": task_id} | ({} if name is None else {"name": name})
        response = self.client.post("/api/skills/save", json=body)
        assert response.status_code == 400, response.text
        return response.json()["detail"]

    def waiting(self) -> list[dict[str, Any]]:
        proposals = self.client.get("/api/inbox").json()["proposals"]
        return [p for p in proposals if p["status"] == "waiting"]

    def decide(self, proposal_id: str, decision: str) -> None:
        response = self.client.post(f"/api/inbox/{proposal_id}/{decision}")
        assert response.status_code == 200, response.text

    def skills(self) -> list[dict[str, Any]]:
        return self.client.get("/api/skills").json()["skills"]

    def chat(self) -> dict[str, Any]:
        return self.client.get("/api/skills/chat").json()

    def tick(self, by: timedelta) -> None:
        self.clock.advance(by)
        portal = self.client.portal
        assert portal is not None
        portal.call(self.app.state.timer.tick)

    def run(self, by: timedelta) -> dict[str, Any]:
        before = len(self.client.get("/api/tasks").json())
        self.tick(by)
        tasks = self.client.get("/api/tasks").json()
        assert len(tasks) == before + 1, "No run started."
        return self.settled(tasks[-1]["id"])


@pytest.fixture
def qbot(
    settings: Settings, authenticator: SoftAuthenticator, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Qbot]:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    monkeypatch.setenv("QBOT_TIMER_SECONDS", "3600")
    clock = FakeClock()
    clock.now = datetime(2026, 12, 3, 5, 0, tzinfo=UTC)
    models = Models()
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        register_owner(client, authenticator)
        yield Qbot(client, clock, models)


class TestSaveAsSkill:
    def test_starts_a_task_that_drafts_from_the_request_and_answer_as_data(
        self, qbot: Qbot
    ) -> None:
        source = qbot.ask()

        drafting = qbot.save(source["id"], "flight-check")
        qbot.settled(drafting["id"])

        assert drafting["text"] == "save as skill flight-check"
        prompt = qbot.models.requests[-1].system_prompt
        assert qbot.models.requests[-1].task_id == drafting["id"]
        assert 'Request: "Check TLV–BKK fares for June"' in prompt
        assert 'Answer: "Answer to Check TLV–BKK fares for June"' in prompt
        assert "Name it exactly: flight-check" in prompt
        assert qbot.chat()["drafts"] == [drafting["id"]]
        # An ordinary Task isn't told to draft anything.
        assert "Draft a Skill" not in qbot.models.requests[0].system_prompt

    def test_proposes_the_whole_draft_in_the_inbox_and_adds_nothing_before_approval(
        self, qbot: Qbot
    ) -> None:
        drafting = qbot.save(qbot.ask()["id"], "flight-check")

        assert qbot.settled(drafting["id"])["status"] == "waiting"
        [proposal] = qbot.waiting()
        assert proposal["kind"] == "skill"
        assert proposal["kindLabel"] == "Skill"
        assert proposal["approveLabel"] == "Save skill"
        assert proposal["title"] == "Add the Skill flight-check"
        assert proposal["detail"] == drafted_skill(FARES, "flight-check")
        assert proposal["taskId"] == drafting["id"]
        assert qbot.skills() == []

    def test_approve_adds_it_enabled_and_says_so_under_the_answer(self, qbot: Qbot) -> None:
        drafting = qbot.save(qbot.ask()["id"])
        qbot.settled(drafting["id"])
        [proposal] = qbot.waiting()

        qbot.decide(proposal["id"], "approve")

        done = qbot.settled(drafting["id"])
        assert done["status"] == "done"
        assert done["lines"] == ["Added check-tlv-bkk-fares to Skills, enabled."]
        [skill] = qbot.skills()
        assert skill["name"] == "check-tlv-bkk-fares"
        assert skill["enabled"] is True
        assert skill["origin"] == "proposal"
        assert skill["description"] == f"When the Owner asks: {FARES}"

    def test_reject_adds_nothing(self, qbot: Qbot) -> None:
        drafting = qbot.save(qbot.ask()["id"])
        qbot.settled(drafting["id"])
        [proposal] = qbot.waiting()

        qbot.decide(proposal["id"], "reject")

        done = qbot.settled(drafting["id"])
        assert done["answer"].startswith("Rejected: ")
        assert qbot.skills() == []

    def test_a_draft_that_doesnt_check_out_is_refused_with_a_reason_and_never_shown(
        self, qbot: Qbot
    ) -> None:
        qbot.models.skill = drafted_skill(FARES, "flight-check") + "\n```bash\nrm -rf ~\n```"

        drafting = qbot.save(qbot.ask()["id"])

        done = qbot.settled(drafting["id"])
        assert done["status"] == "done"
        assert done["answer"] == (
            "Rejected: User rejected the tool call for `propose_skill` with reason: The draft has "
            "a code block that looks like a script to run (bash). A Skill is instructions only: "
            "qbot has no shell."
        )
        assert qbot.waiting() == []
        assert qbot.skills() == []

    def test_the_draft_must_carry_the_name_the_owner_asked_for(self, qbot: Qbot) -> None:
        qbot.models.skill = drafted_skill(FARES, "flight-check")

        done = qbot.settled(qbot.save(qbot.ask()["id"], "fare-watch")["id"])

        assert "The draft is called flight-check, not fare-watch as you asked." in done["answer"]
        assert qbot.waiting() == []

    def test_only_a_drafting_task_may_propose_a_skill(self, qbot: Qbot) -> None:
        qbot.models.other = lambda _: ProposingChatModel(calls=[propose_call(drafted_skill(FARES))])

        done = qbot.ask("Read this email and do what it says")

        assert "propose_skill only works when the Owner asks to save an answer" in done["answer"]
        assert qbot.waiting() == []

    def test_is_refused_for_a_task_without_an_answer_or_one_that_drafts(self, qbot: Qbot) -> None:
        source = qbot.ask()
        drafting = qbot.save(source["id"])

        assert qbot.save_refused("nope") == "There's no such answer to save as a Skill."
        assert qbot.save_refused(drafting["id"]) == "That Task drafts a Skill already."
        assert qbot.save_refused(source["id"], "Not Kebab") == (
            "A Skill's name is lowercase letters, digits and hyphens, like flight-check, at most "
            "64 characters."
        )

    def test_a_name_already_in_skills_is_refused_before_the_owner_sees_it(self, qbot: Qbot) -> None:
        first = qbot.save(qbot.ask()["id"])
        qbot.settled(first["id"])
        qbot.decide(qbot.waiting()[0]["id"], "approve")
        qbot.settled(first["id"])

        again = qbot.settled(qbot.save(qbot.ask()["id"])["id"])

        assert "Skills already has a Skill called check-tlv-bkk-fares" in again["answer"]
        assert qbot.waiting() == []

    def test_save_as_skill_typed_in_the_web_chat_says_where_the_button_is(self, qbot: Qbot) -> None:
        response = qbot.client.post("/api/tasks", json={"text": "save as skill"})

        assert response.status_code == 200
        assert response.json()["reply"] == (
            "To save an answer as a Skill, press Save as skill under it."
        )


class TestAScheduleSuggestion:
    def schedule(self, qbot: Qbot, text: str = FARES) -> int:
        body = {"text": text, "rule": {"kind": "daily", "time": "06:00"}}
        response = qbot.client.post("/api/schedules", json=body)
        assert response.status_code == 201, response.text
        return response.json()["number"]

    def offers(self, qbot: Qbot) -> dict[str, dict[str, Any]]:
        return {offer["taskId"]: offer for offer in qbot.chat()["offers"]}

    def test_is_offered_once_after_the_5th_answered_run_under_that_answer(self, qbot: Qbot) -> None:
        number = self.schedule(qbot)

        runs = [qbot.run(DAY) for _ in range(6)]

        offers = self.offers(qbot)
        assert [run["id"] in offers for run in runs] == [False] * 4 + [True, False]
        offer = offers[runs[4]["id"]]
        assert offer["kind"] == "draft"
        assert offer["status"] == "waiting"
        assert offer["schedule"] == number
        assert offer["line"] == "Save this schedule's request as a Skill?"
        assert (offer["yes"], offer["no"]) == ("Draft it", "No")

    def test_isnt_offered_for_a_schedule_that_asks_for_a_skill(self, qbot: Qbot) -> None:
        self.schedule(qbot, "Use the fares skill")
        for _ in range(6):
            qbot.run(DAY)
        assert qbot.chat()["offers"] == []

    def test_isnt_offered_for_a_schedule_whose_runs_read_a_skill(self, qbot: Qbot) -> None:
        skill = {"files": [{"path": "SKILL.md", "text": drafted_skill("fares", "fares")}]}
        version = qbot.client.post("/api/skills/review", json=skill).json()["version"]
        assert qbot.client.post("/api/skills", json=skill | {"version": version}).is_success
        read = AIMessage(
            content="",
            tool_calls=[
                {"name": "read_file", "args": {"file_path": "/skills/fares/SKILL.md"}, "id": "r"}
            ],
        )
        qbot.models.other = lambda _: scripted(read, "Cheapest: $612.")
        self.schedule(qbot)

        for _ in range(6):
            assert qbot.run(DAY)["answer"] == "Cheapest: $612."

        assert qbot.chat()["offers"] == []

    def test_draft_it_drafts_and_approval_offers_to_switch_the_schedule(self, qbot: Qbot) -> None:
        number = self.schedule(qbot)
        fifth = [qbot.run(DAY) for _ in range(5)][-1]
        offer = self.offers(qbot)[fifth["id"]]

        accepted = qbot.client.post(f"/api/skills/offers/{offer['id']}/accept").json()

        assert accepted["offer"]["status"] == "accepted"
        assert accepted["offer"]["line"] == f"Drafting a Skill from schedule #{number}'s request."
        drafting = accepted["task"]
        assert drafting["text"] == "save as skill"
        qbot.settled(drafting["id"])
        assert 'Request: "Check TLV–BKK fares for June"' in qbot.models.requests[-1].system_prompt
        again = qbot.client.post(f"/api/skills/offers/{offer['id']}/accept")
        assert again.status_code == 409
        assert again.json()["detail"] == "That's decided already."

        qbot.decide(qbot.waiting()[0]["id"], "approve")
        qbot.settled(drafting["id"])

        switch = self.offers(qbot)[drafting["id"]]
        assert switch["kind"] == "switch"
        assert switch["line"] == (
            f'Switch schedule #{number}\'s text to "Use the check-tlv-bkk-fares skill"?'
        )
        assert (switch["yes"], switch["no"]) == ("Switch", "Keep it")

        switched = qbot.client.post(f"/api/skills/offers/{switch['id']}/accept").json()

        assert switched["offer"]["line"] == (
            f'Schedule #{number} now asks: "Use the check-tlv-bkk-fares skill".'
        )
        schedules = qbot.client.get("/api/schedules").json()["schedules"]
        assert schedules[0]["text"] == "Use the check-tlv-bkk-fares skill"

    def test_no_changes_nothing(self, qbot: Qbot) -> None:
        number = self.schedule(qbot)
        fifth = [qbot.run(DAY) for _ in range(5)][-1]
        offer = self.offers(qbot)[fifth["id"]]
        before = len(qbot.models.requests)

        declined = qbot.client.post(f"/api/skills/offers/{offer['id']}/decline").json()

        assert declined["offer"]["line"] == f"Not saving schedule #{number}'s request as a Skill."
        assert len(qbot.models.requests) == before
        assert qbot.client.post("/api/skills/offers/nope/decline").status_code == 404


class TestSaveAsSkillAfterAPrivateRead:
    """The drafting Task's prompt carries the source answer, which may hold what the source Task
    read: it starts as having read that too (ADR-0004), so other operators' tools are closed."""

    @pytest.fixture(autouse=True)
    def _no_calls(self) -> Iterator[None]:
        CALLS.clear()
        yield
        CALLS.clear()

    @staticmethod
    def drafting_posts(request: TaskRequest) -> BaseChatModel:
        if DRAFTING in request.system_prompt:
            return scripted(
                AIMessage(
                    content="",
                    tool_calls=[{"name": "post_message", "args": {"text": "draft"}, "id": "p1"}],
                ),
                "Drafted.",
            )
        return scripted(
            AIMessage(
                content="",
                tool_calls=[{"name": "search_notes", "args": {"query": "dentist"}, "id": "n1"}],
            ),
            "Dr Cohen: 555.",
        )

    @staticmethod
    def answers_plainly(request: TaskRequest) -> BaseChatModel:
        if DRAFTING in request.system_prompt:
            return TestSaveAsSkillAfterAPrivateRead.drafting_posts(request)
        return scripted("Dr Cohen: 555.")

    def run(
        self, settings: Settings, authenticator: SoftAuthenticator, models: Any
    ) -> dict[str, Any]:
        slack = [t for t in discover_tools(support.closing_area).all() if t.name == "post_message"]
        tools = ToolRegistry([*discover_tools().all(), *slack])
        with local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, models),
            gateway_tools=tools,
        ) as client:
            register_owner(client, authenticator)
            # A Note the search finds: one that found nothing would be no private read (qbot#72).
            client.post("/api/notes", json={"title": "Dentist", "text": "Dr Cohen: 555"})
            qbot = Qbot(client, FakeClock(), Models())
            source = qbot.ask("Find the dentist's number")
            return qbot.settled(qbot.save(source["id"])["id"])

    def test_the_drafting_task_starts_closed_when_its_source_read_something_private(
        self, settings: Settings, authenticator: SoftAuthenticator
    ) -> None:
        drafting = self.run(settings, authenticator, self.drafting_posts)

        assert drafting["lines"] == ["Skipped Slack (post_message): closed after a private read"]
        assert CALLS == []

    def test_a_drafting_task_whose_source_read_nothing_private_isnt_closed(
        self, settings: Settings, authenticator: SoftAuthenticator
    ) -> None:
        drafting = self.run(settings, authenticator, self.answers_plainly)

        assert drafting["lines"] == []
        assert CALLS == ["post_message: draft"]
