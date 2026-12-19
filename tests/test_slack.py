"""qbot's Slack app, on a fake Slack: who it answers, Tasks and Conversations in threads, live
progress, chat commands with their buttons, and Approve/Reject. The agent runs in-process on
scripted models; the real app (Tasks, the Inbox, Lists, to-dos) is behind it."""

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import support.approval_area
from qbot.agent.protocol import TaskRequest
from qbot.gateway.tools import discover_tools
from qbot.slack.surface import SlackSurface
from qbot.surfaces.owners import SIX_DIGITS, OneTimeCode
from qbot.tasks.runner import InProcessAgentRunner
from qbot.settings import Settings
from support.agents import TalkingModels
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_slack import OWNER, STRANGER, FakeSlack, Sent, click, dm, mention
from support.proposing_model import proposing

CODE = "482913"


class SlackApp:
    """The app with a Slack surface on a fake Slack."""

    def __init__(self, client: TestClient, clock: FakeClock) -> None:
        self.client = client
        self.clock = clock
        app = client.app
        assert isinstance(app, FastAPI)
        self.app = app
        self.slack = FakeSlack()
        self.claims = OneTimeCode(SIX_DIGITS, clock, new_code=lambda: CODE)
        self.surface = SlackSurface(
            database=app.state.database,
            tasks=app.state.tasks,
            clock=clock,
            api=self.slack,
            claims=self.claims,
        )

    def send(self, event: dict[str, Any]) -> None:
        self.client.portal.call(self.surface.on_event, event)  # pyright: ignore[reportOptionalMemberAccess]

    def press(self, payload: dict[str, Any]) -> None:
        self.client.portal.call(self.surface.on_block_actions, payload)  # pyright: ignore[reportOptionalMemberAccess]

    def claim(self) -> None:
        self.claims.start()
        self.send(dm(f"claim {CODE}", "0.1"))

    def until(self, check: Callable[[], Any], what: str = "it") -> Any:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            found = check()
            if found:
                return found
            time.sleep(0.02)
        raise AssertionError(f"Timed out waiting for {what}: {self.slack.words()}")

    def message(self, starting: str) -> Sent:
        return self.until(
            lambda: next((m for m in self.slack.messages if m.words.startswith(starting)), None),
            repr(starting),
        )


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def slack_app(settings: Settings, clock: FakeClock, models: TalkingModels) -> Iterator[SlackApp]:
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        made = SlackApp(client, clock)
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


class TestOnlyTheOwner:
    def test_before_anyone_claims_qbot_it_answers_no_one(self, slack_app: SlackApp) -> None:
        slack_app.send(dm("what's on today?", "1.0"))
        assert slack_app.slack.words() == [
            "qbot doesn't know who its owner is yet, so it answers no one here. Open qbot's "
            "Settings → Slack, start a claim, then DM me the code it shows."
        ]

    def test_the_owner_claims_qbot_with_the_code_in_a_dm(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        assert slack_app.slack.words() == [
            "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
        ]
        assert slack_app.surface.claim_refusal is None

    def test_a_wrong_code_is_refused_and_the_code_works_once(self, slack_app: SlackApp) -> None:
        slack_app.claims.start()
        slack_app.send(dm("claim 000000", "1.0", user=STRANGER))
        slack_app.send(dm(f"claim {CODE}", "2.0"))
        slack_app.send(dm(f"claim {CODE}", "3.0", user=STRANGER))
        refused = (
            "That claim didn't work. To claim qbot, start a claim in qbot's Settings → Slack, "
            "then DM me the one-time code it shows."
        )
        claimed = "You're now qbot's owner here. Ask me anything, in a DM or with a mention."
        assert slack_app.slack.words() == [refused, claimed, refused]
        assert slack_app.surface.claim_refusal == (
            "A claim code reached the bot, but no claim was running. Start one here first: "
            "restarting qbot cancels a claim."
        )

    def test_a_code_said_in_a_channel_is_void(self, slack_app: SlackApp) -> None:
        slack_app.claims.start()
        slack_app.send(mention(f"claim {CODE}", "1.0"))
        slack_app.send(dm(f"claim {CODE}", "2.0"))
        assert slack_app.slack.words()[1].startswith("That claim didn't work.")
        assert slack_app.claims.pending() is None

    def test_anyone_else_is_told_only_the_owner_can_ask_and_nothing_runs(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "1.0", user=STRANGER))
        slack_app.send(mention("todo buy milk", "2.0", user=STRANGER))
        assert slack_app.slack.words()[1:] == [
            "Only qbot's owner can ask qbot.",
            "Only qbot's owner can ask qbot.",
        ]
        assert models.seen == []


class TestTasks:
    def test_a_dm_asks_qbot_and_the_answer_comes_in_its_thread(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "5.0"))
        answer = slack_app.message("qbot: Answer to what's on today?")
        assert (answer.channel, answer.thread_ts) == (f"D{OWNER}", "5.0")
        working = slack_app.message("Done in")
        assert working.edits[-1] == "Done in 0s"
        assert working.thread_ts == "5.0"
        assert slack_app.slack.messages.index(working) < slack_app.slack.messages.index(answer)

    def test_a_reply_in_the_thread_continues_its_conversation(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("what's on today?", "5.0"))
        slack_app.message("qbot: Answer to what's on today?")
        slack_app.send(dm("and tomorrow?", "6.0", thread_ts="5.0"))
        slack_app.message("qbot: Answer to and tomorrow?")
        assert "Answer to what's on today?" in models.sent("and tomorrow?")
        slack_app.send(dm("something new", "7.0"))
        slack_app.message("qbot: Answer to something new")
        assert "Answer to what's on today?" not in models.sent("something new")

    def test_a_message_while_its_conversation_works_waits_its_turn(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        held = models.hold("slow one")
        slack_app.send(dm("slow one", "5.0"))
        slack_app.message("Asked qbot. It's working on it.")
        slack_app.send(dm("next one", "6.0", thread_ts="5.0"))
        queued = slack_app.message("Queued: I'll take this once I've answered the last one.")
        held.set()
        slack_app.message("qbot: Answer to next one")
        slack_app.until(lambda: queued.edits and queued.edits[-1].startswith("Done in"), "Done")

    def test_a_mention_in_a_channel_is_answered_in_its_thread(self, slack_app: SlackApp) -> None:
        slack_app.claim()
        slack_app.send(mention("what's on today?", "8.0"))
        answer = slack_app.message("qbot: Answer to what's on today?")
        assert (answer.channel, answer.thread_ts) == ("CTEAM", "8.0")

    def test_other_channel_messages_and_bots_are_not_for_qbot(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send({**dm("hi", "8.0"), "channel": "CTEAM", "channel_type": "channel"})
        slack_app.send({**dm("hi", "9.0"), "bot_id": "B1"})
        slack_app.send({**dm("hi", "9.5"), "subtype": "message_changed"})
        time.sleep(0.2)
        assert len(slack_app.slack.messages) == 1
        assert models.seen == []

    def test_the_answer_is_block_kit_with_its_table_and_the_apps_lines(
        self, slack_app: SlackApp, models: TalkingModels
    ) -> None:
        slack_app.claim()
        slack_app.send(dm("prices\n| a | b |\n|---|---|\n| 1 | <2> |", "5.0"))
        answer = slack_app.message("qbot: Answer to prices")
        assert [block["type"] for block in answer.blocks or []] == ["rich_text", "table", "rich_text"]
        assert answer.text == (
            "*qbot:* Answer to prices\n| a | b |\n|---|---|\n| 1 | &lt;2&gt; |\n_Sonnet 5.5_"
        )
        assert answer.blocks is not None
        assert answer.blocks[-1]["elements"] == [
            {
                "type": "rich_text_section",
                "elements": [{"type": "text", "text": "Sonnet 5.5", "style": {"italic": True}}],
            }
        ]


class SteppedRunner:
    """An agent that writes its lines one at a time, each once the test lets it (`next()`),
    moving the app's clock on by `every` first."""

    def __init__(self, clock: FakeClock, lines: list[dict[str, Any]], every: timedelta) -> None:
        self.clock = clock
        self.lines = lines
        self.every = every
        self.go = threading.Semaphore(0)

    def next(self) -> None:
        self.go.release()

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        for line in self.lines:
            while not self.go.acquire(blocking=False):
                await asyncio.sleep(0.01)
            self.clock.advance(self.every)
            yield json.dumps(line)


def test_progress_edits_the_working_message_at_most_every_10_seconds(
    settings: Settings, clock: FakeClock
) -> None:
    runner = SteppedRunner(
        clock,
        [
            {"type": "step", "tool": "write_todos"},
            {"type": "plan", "items": [{"text": "Look", "status": "completed"},
                                       {"text": "Tell", "status": "pending"}]},
            {"type": "step", "tool": "task"},
            {"type": "answer", "text": "All done."},
        ],
        every=timedelta(seconds=6),
    )
    with local_client(settings, clock=clock, agent_runner=lambda gateway: runner) as client:
        slack_app = SlackApp(client, clock)
        slack_app.claim()
        slack_app.send(dm("plan my day", "5.0"))
        working = slack_app.message("Asked qbot. It's working on it.")
        runner.next()  # 6s: too soon to edit
        time.sleep(0.2)
        assert working.edits == []
        runner.next()  # 12s: the Plan
        slack_app.until(lambda: working.edits, "an edit")
        assert working.edits == ["Working (12s): Updating its Plan · 1 of 2 done"]
        runner.next()  # 18s: too soon again
        time.sleep(0.2)
        runner.next()  # 24s: the answer
        slack_app.message("qbot: All done.")
        slack_app.until(lambda: working.edits[-1].startswith("Done"), "Done")
        assert working.edits == [
            "Working (12s): Updating its Plan · 1 of 2 done",
            "Done in 24s",
        ]
        client.portal.call(slack_app.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]


@pytest.fixture
def proposing_app(
    settings: Settings, clock: FakeClock, authenticator: SoftAuthenticator
) -> Iterator[SlackApp]:
    SENT.clear()
    with local_client(
        settings,
        clock=clock,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, proposing()),
        gateway_tools=discover_tools(support.approval_area),
    ) as client:
        register_owner(client, authenticator)
        made = SlackApp(client, clock)
        made.claim()
        yield made
        client.portal.call(made.surface.aclose)  # pyright: ignore[reportOptionalMemberAccess]
    SENT.clear()


class TestProposals:
    def test_a_proposal_waits_with_approve_and_reject_and_approve_runs_it(
        self, proposing_app: SlackApp
    ) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        assert proposal.words == "Message: Send a message to Dana\nRunning late."
        assert proposal.text == "Waiting for your approval: Message: Send a message to Dana"
        assert proposal.thread_ts == "5.0"
        assert [b["text"]["text"] for b in proposal.buttons()] == ["Approve", "Reject"]
        working = proposing_app.slack.messages[1]
        proposing_app.until(lambda: working.edits, "an edit")
        assert working.edits[-1] == "Waiting for your approval in the Inbox"
        proposing_app.press(click(proposal, "Approve"))
        answer = proposing_app.message("qbot: Approved: Sent to Dana.")
        assert answer.words.endswith("Sent 1 message to Dana.\nSonnet 5.5")
        assert SENT == ["Dana: Running late."]
        assert proposal.buttons() == []
        assert proposal.words.endswith("*Approved*")

    def test_reject_tells_the_model_and_nothing_is_sent(self, proposing_app: SlackApp) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposing_app.press(click(proposal, "Reject"))
        proposing_app.message("qbot: Rejected:")
        assert SENT == []
        assert proposal.words.endswith("*Rejected*")

    def test_a_decision_in_the_inbox_changes_the_slack_message(
        self, proposing_app: SlackApp
    ) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposal_id = proposal.button("Approve")["value"]
        response = proposing_app.client.post(f"/api/inbox/{proposal_id}/approve")
        assert response.status_code == 200, response.text
        proposing_app.client.portal.call(proposing_app.surface.deliver)  # pyright: ignore[reportOptionalMemberAccess]
        proposing_app.until(lambda: proposal.buttons() == [], "the buttons to go")
        assert proposal.words.endswith("*Approved*")
        proposing_app.press(click_value(proposal, "proposal_approve", proposal_id))
        assert proposing_app.slack.messages[-1].words.startswith(
            "Couldn't do that: That Proposal was already approved."
        )

    def test_only_the_owner_decides(self, proposing_app: SlackApp) -> None:
        proposing_app.send(dm("tell Dana I'm late", "5.0"))
        proposal = proposing_app.message("Message: Send a message to Dana")
        proposing_app.press(click(proposal, "Approve", user=STRANGER))
        assert proposing_app.slack.messages[-1].words == "Only qbot's owner can ask qbot."
        assert proposal.buttons() != []
        assert SENT == []


def click_value(sent: Sent, action_id: str, value: str) -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": OWNER},
        "channel": {"id": sent.channel},
        "message": {"ts": sent.ts},
        "actions": [{"action_id": action_id, "value": value}],
    }
